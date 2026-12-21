import hashlib

from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.mail import send_mail
from django.db import models, transaction
from django.db.models import Q, F
from django.utils import timezone

from organizations.models import Organization
from tracker.models import RenewalItem
from .models import (
    NotificationAlertState,
    NotificationContact,
    NotificationLog,
    NotificationPreference,
    NotificationQueue,
    NotificationSchedule,
)


def get_upcoming_items(organization=None, today=None):
    """Return active items within their category-specific alert windows."""
    today = today or timezone.localdate()

    items = RenewalItem.objects.filter(
        status='active',
        organization__is_active=True,
        category__is_active=True,
    ).select_related('organization', 'category')

    if organization is not None:
        items = items.filter(organization=organization)

    eligible_items = []

    for item in items:
        days_remaining = (item.due_date - today).days

        if 0 <= days_remaining <= item.category.default_alert_days:
            eligible_items.append(item)

    return eligible_items


def get_item_recipients(item):
    """Return active matching contacts with enabled preferences, deduplicated by email."""
    contacts = NotificationContact.objects.filter(
        organization_id=item.organization_id,
        is_active=True,
    ).select_related(
        'category',
        'renewal_item',
        'preference',
    )

    level_priority = {'organization': 0, 'category': 1, 'item': 2}
    deduped_by_email = {}

    for contact in contacts:
        if contact.level == 'organization':
            matches_item = True
        elif contact.level == 'category':
            matches_item = contact.category_id == item.category_id
        elif contact.level == 'item':
            matches_item = contact.renewal_item_id == item.pk
        else:
            matches_item = False

        if not matches_item:
            continue

        try:
            preference = contact.preference
        except NotificationPreference.DoesNotExist:
            preference, _ = NotificationPreference.objects.get_or_create(
                contact=contact
            )

        if not preference.is_enabled:
            continue

        norm_email = (contact.email or '').strip().lower()
        existing = deduped_by_email.get(norm_email)
        if existing is None or level_priority.get(contact.level, 99) < level_priority.get(existing.level, 99):
            deduped_by_email[norm_email] = contact

    return list(deduped_by_email.values())


def get_notification_candidates(organization=None, today=None):
    """Combine eligible items with their matching contacts."""
    today = today or timezone.localdate()
    candidates = []

    for item in get_upcoming_items(
        organization=organization,
        today=today,
    ):
        for contact in get_item_recipients(item):
            candidates.append({
                'item': item,
                'contact': contact,
                'days_remaining': (item.due_date - today).days,
            })

    return candidates


def _get_item_payload(candidate):
    """Build the item data stored in a queue entry."""
    item = candidate['item']

    return {
        'item_id': str(item.pk),
        'item_name': item.item_name,
        'category': item.category.name,
        'reference_number': item.reference_number or '',
        'due_date': item.due_date.isoformat(),
        'days_remaining': candidate['days_remaining'],
        'owner_name': item.owner_name or '',
    }


def generate_notification_queue(
    organization=None,
    frequency='daily',
    now=None,
):
    """
    Generate daily or weekly notification queue entries.

    Returns the number of newly created queue entries.
    """
    if frequency not in ('daily', 'weekly', 'monthly'):
        raise ValueError(
            "Frequency must be 'daily', 'weekly' or 'monthly'."
        )

    now = now or timezone.now()
    created_count = 0

    organizations = Organization.objects.filter(is_active=True)

    if organization is not None:
        organizations = organizations.filter(pk=organization.pk)

    for org in organizations:
        schedule, _ = NotificationSchedule.objects.get_or_create(
            organization=org
        )

        if not schedule.is_enabled:
            continue

        org_timezone = ZoneInfo(org.timezone_name)
        local_now = now.astimezone(org_timezone)
        local_date = local_now.date()

        if frequency == 'weekly':
            if local_now.strftime('%A').lower() != schedule.digest_day:
                continue

        if frequency == 'monthly':
            if local_date.day != 1:
                continue

        candidates = get_notification_candidates(
            organization=org,
            today=local_date,
        )

        # Weekly digests also respect the organisation's look-ahead limit.
        if frequency == 'weekly':
            candidates = [
                candidate for candidate in candidates
                if candidate['days_remaining'] <= schedule.look_ahead_days
            ]

        # Keep only contacts configured for this frequency.
        grouped = defaultdict(list)

        for candidate in candidates:
            contact = candidate['contact']

            if contact.preference.frequency != frequency:
                continue

            grouping = contact.preference.grouping
            item = candidate['item']

            if grouping == 'all':
                bucket = 'all'
            elif grouping == 'category':
                bucket = f'category:{item.category_id}'
            else:
                bucket = f'item:{item.pk}'

            grouped[(contact.pk, bucket)].append(candidate)

        scheduled_at = datetime.combine(
            local_date,
            schedule.digest_time,
        ).replace(tzinfo=org_timezone)

        if frequency == 'daily':
            period_key = local_date.strftime('%Y-%m-%d')
            notification_type = 'daily'

        elif frequency == 'weekly':
            iso_year, iso_week, _ = local_date.isocalendar()
            period_key = f'{iso_year}-W{iso_week:02d}'
            notification_type = 'weekly'

        else:
            period_key = local_date.strftime('%Y-%m')
            notification_type = 'monthly'

        for (contact_id, bucket), contact_candidates in grouped.items():
            contact = contact_candidates[0]['contact']

            item_payloads = [
                _get_item_payload(candidate)
                for candidate in contact_candidates
            ]

            renewal_item = None

            if bucket.startswith('item:'):
                renewal_item = contact_candidates[0]['item']

            deduplication_key = (
                f'{notification_type}:{contact.scope_key}:'
                f'{period_key}:{bucket}'
            )

            _, created = NotificationQueue.objects.get_or_create(
                deduplication_key=deduplication_key,
                defaults={
                    'organization': org,
                    'contact': contact,
                    'renewal_item': renewal_item,
                    'recipient_email': contact.email,
                    'notification_type': notification_type,
                    'scheduled_at': scheduled_at,
                    'payload': {
                        'frequency': frequency,
                        'grouping': contact.preference.grouping,
                        'items': item_payloads,
                    },
                },
            )

            if created:
                created_count += 1

    return created_count


def generate_immediate_notification_queue(organization=None, now=None):
    """
    Generate immediate alerts when an item enters a contact's alert window.

    The first run establishes a baseline, even when no items are
    currently eligible for alerts.
    """
    now = now or timezone.now()
    created_count = 0

    organizations = Organization.objects.filter(is_active=True)

    if organization is not None:
        organizations = organizations.filter(pk=organization.pk)

    for org in organizations:
        schedule, _ = NotificationSchedule.objects.get_or_create(
            organization=org
        )

        if not schedule.is_enabled:
            continue

        org_timezone = ZoneInfo(org.timezone_name)
        local_now = now.astimezone(org_timezone)
        today = local_now.date()

        candidates = get_notification_candidates(
            organization=org,
            today=today,
        )

        eligible_pairs = {
            (candidate['contact'].pk, candidate['item'].pk)
            for candidate in candidates
        }

        existing_states = NotificationAlertState.objects.filter(
            contact__organization=org,
            is_in_scope=True,
        )

        for state in existing_states:
            if (state.contact_id, state.renewal_item_id) not in eligible_pairs:
                state.is_in_scope = False
                state.last_checked_at = now
                state.save(update_fields=[
                    'is_in_scope',
                    'last_checked_at',
                ])

        first_run = not schedule.immediate_alerts_initialized

        # Mark initialization even when there are no eligible candidates.
        if first_run:
            schedule.immediate_alerts_initialized = True
            schedule.save(update_fields=['immediate_alerts_initialized'])

        for candidate in candidates:
            item = candidate['item']
            contact = candidate['contact']

            signature_source = (
                f'{item.organization_id}:'
                f'{item.category_id}:'
                f'{item.due_date.isoformat()}:'
                f'{item.category.default_alert_days}'
            )

            scope_signature = hashlib.sha256(
                signature_source.encode('utf-8')
            ).hexdigest()

            state, created = NotificationAlertState.objects.get_or_create(
                contact=contact,
                renewal_item=item,
                defaults={
                    'scope_signature': scope_signature,
                    'is_in_scope': True,
                    'entered_scope_at': now,
                },
            )

            if first_run:
                continue

            entered_scope = (
                created
                or not state.is_in_scope
                or state.scope_signature != scope_signature
            )

            if not entered_scope:
                continue

            state.scope_signature = scope_signature
            state.is_in_scope = True
            state.entered_scope_at = now
            state.last_checked_at = now
            state.save(update_fields=[
                'scope_signature',
                'is_in_scope',
                'entered_scope_at',
                'last_checked_at',
            ])

            payload = _get_item_payload(candidate)

            deduplication_key = (
                f'immediate:{contact.scope_key}:'
                f'{item.pk}:{scope_signature}'
            )

            _, queue_created = NotificationQueue.objects.get_or_create(
                deduplication_key=deduplication_key,
                defaults={
                    'organization': org,
                    'contact': contact,
                    'renewal_item': item,
                    'recipient_email': contact.email,
                    'notification_type': 'immediate',
                    'scheduled_at': now,
                    'payload': {
                        'frequency': 'immediate',
                        'grouping': 'item',
                        'items': [payload],
                    },
                },
            )

            if queue_created:
                created_count += 1

    return created_count

def _build_notification_email(queue):
    """Build a readable plain-text email from a queue entry."""
    notification_type = queue.notification_type.replace('_', ' ').title()
    items = queue.payload.get('items', [])

    subject = f'{notification_type} - Renewal & DueDate Tracker'

    lines = [
        'Hello,',
        '',
        'Here are your renewal and expiry reminders:',
        '',
    ]

    for item in items:
        lines.extend([
            f"Item: {item.get('item_name', 'N/A')}",
            f"Category: {item.get('category', 'N/A')}",
            f"Reference: {item.get('reference_number') or 'N/A'}",
            f"Due date: {item.get('due_date', 'N/A')}",
            f"Days remaining: {item.get('days_remaining', 'N/A')}",
            f"Owner: {item.get('owner_name') or 'N/A'}",
            '',
        ])

    lines.extend([
        'Please review these items and take the necessary action.',
        '',
        'Regards,',
        'Renewal & DueDate Tracker',
    ])

    return subject, '\n'.join(lines)


def process_notification_queue(batch_size=100, now=None):
    now = now or timezone.now()

    sent = 0
    failed = 0
    cancelled = 0

    queue_ids = list(
        NotificationQueue.objects.filter(
            Q(status='pending') |
            Q(status='failed', attempts__lt=F('max_attempts')),
            scheduled_at__lte=now,
        )
        .order_by('scheduled_at', 'created_at')
        .values_list('id', flat=True)[:batch_size]
    )

    for queue_id in queue_ids:
        with transaction.atomic():
            queue = (
                NotificationQueue.objects
                .select_for_update()
                .select_related('organization', 'contact')
                .get(id=queue_id)
            )

            if queue.status not in ('pending', 'failed'):
                continue

            if queue.attempts >= queue.max_attempts:
                continue

            if (
                not queue.organization.is_active
                or not queue.contact.is_active
            ):
                queue.status = 'cancelled'
                queue.save(update_fields=['status'])
                cancelled += 1
                continue

            queue.status = 'processing'
            queue.attempts += 1
            queue.save(update_fields=['status', 'attempts'])

        subject = 'Renewal Reminder'
        try:
            subject, message = _build_notification_email(queue)

            result = send_mail(
                subject=subject,
                message=message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[queue.contact.email],
                fail_silently=False,
            )

            if result != 1:
                raise RuntimeError('Email was not accepted by the email backend.')

        except Exception as exc:
            with transaction.atomic():
                queue = NotificationQueue.objects.select_for_update().get(
                    id=queue_id
                )

                queue.error_message = str(exc)
                queue.status = (
                    'failed'
                    if queue.attempts >= queue.max_attempts
                    else 'pending'
                )
                queue.scheduled_at = now + timedelta(minutes=5)
                queue.save(
                    update_fields=[
                        'error_message',
                        'status',
                        'scheduled_at',
                    ]
                )

                NotificationLog.objects.create(
                    organization=queue.organization,
                    contact=queue.contact,
                    queue_entry=queue,
                    recipient_email=queue.contact.email,
                    notification_type=queue.notification_type,
                    subject=subject,
                    status='failed',
                    attempt_number=queue.attempts,
                    error_message=str(exc),
                    payload=queue.payload,
                )

            failed += 1
            continue

        with transaction.atomic():
            queue = NotificationQueue.objects.select_for_update().get(
                id=queue_id
            )

            queue.status = 'sent'
            queue.sent_at = now
            queue.error_message = ''
            queue.save(
                update_fields=[
                    'status',
                    'sent_at',
                    'error_message',
                ]
            )

            NotificationLog.objects.create(
                organization=queue.organization,
                contact=queue.contact,
                queue_entry=queue,
                recipient_email=queue.contact.email,
                notification_type=queue.notification_type,
                subject=subject,
                status='sent',
                attempt_number=queue.attempts,
                payload=queue.payload,
                sent_at=now,
            )

            NotificationPreference.objects.filter(
                contact=queue.contact
            ).update(last_sent_at=now)

            if queue.notification_type == 'weekly':
                remaining_weekly = NotificationQueue.objects.filter(
                    organization=queue.organization,
                    notification_type='weekly',
                    scheduled_at__date=queue.scheduled_at.date(),
                ).exclude(
                    status__in=('sent', 'cancelled')
                ).exists()

                if not remaining_weekly:
                    NotificationSchedule.objects.filter(
                        organization=queue.organization
                    ).update(last_digest_at=now)

        sent += 1

    return {
        'sent': sent,
        'failed': failed,
        'cancelled': cancelled,
    }