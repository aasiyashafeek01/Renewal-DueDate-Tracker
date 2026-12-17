from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods,require_POST

from tracker.models import AuditLog
from tracker.views import can_manage_categories, get_accessible_organizations
from organizations.models import Organization, OrganizationMembership

from .forms import (
    CategoryNotificationContactForm,
    ItemContactPreferenceForm,
    NotificationScheduleForm,
    OrgNotificationContactForm,
)
from .models import (
    NotificationContact,
    NotificationLog,
    NotificationPreference,
    NotificationQueue,
    NotificationSchedule,
)


def _get_managed_organization(user, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(user),
        pk=organization_id,
    )
    if not can_manage_categories(user, organization):
        raise PermissionDenied
    return organization

def _get_navigation_role(user, organization):
    if user.is_application_superuser:
        return 'Super User'

    membership = get_object_or_404(
        OrganizationMembership,
        user=user,
        organization=organization,
        is_active=True,
    )
    return membership.get_role_display()

def _ensure_org_schedule(organization):
    schedule, _ = NotificationSchedule.objects.get_or_create(
        organization=organization,
    )
    return schedule


def _has_other_active_org_contact(organization, exclude_pk):
    return (
        NotificationContact.objects.filter(
            organization=organization,
            level='organization',
            is_active=True,
        )
        .exclude(pk=exclude_pk)
        .exists()
    )

def _lock_organization(organization_id):
    return Organization.objects.select_for_update().get(pk=organization_id)

def _contact_snapshot(contact):
    pref = getattr(contact, 'preference', None)
    return {
        'level': contact.level,
        'category_id': contact.category_id,
        'renewal_item_id': str(contact.renewal_item_id) if contact.renewal_item_id else None,
        'name': contact.name,
        'email': contact.email,
        'is_active': contact.is_active,
        'frequency': pref.frequency if pref else None,
        'grouping': pref.grouping if pref else None,
        'alerts_enabled': pref.is_enabled if pref else None,
    }


@login_required
def notification_settings(request, organization_id):
    organization = _get_managed_organization(request.user, organization_id)
    schedule = _ensure_org_schedule(organization)

    contacts_qs = (
        NotificationContact.objects.filter(organization=organization)
        .select_related('preference', 'category', 'renewal_item')
        .order_by('level', 'name', 'email')
    )
    contacts = list(contacts_qs)
    created_missing = False
    for contact in contacts:
        try:
            _ = contact.preference
        except NotificationPreference.DoesNotExist:
            NotificationPreference.objects.get_or_create(contact=contact)
            created_missing = True

    if created_missing:
        # Re-fetch so select_related populates contact.preference without stale cached None.
        contacts = list(contacts_qs)

    org_contacts = [c for c in contacts if c.level == 'organization']
    category_contacts = [c for c in contacts if c.level == 'category']
    item_contacts = [c for c in contacts if c.level == 'item']
    active_org_contact_count = sum(1 for c in org_contacts if c.is_active)

    return render(request, 'notifications/settings.html', {
        'organization': organization,
        'role': _get_navigation_role(request.user, organization),
        'schedule': schedule,
        'org_contacts': org_contacts,
        'category_contacts': category_contacts,
        'item_contacts': item_contacts,
        'active_org_contact_count': active_org_contact_count,
    })


@login_required
def schedule_edit(request, organization_id):
    organization = _get_managed_organization(request.user, organization_id)
    schedule = _ensure_org_schedule(organization)
    old_values = {
        'digest_day': schedule.digest_day,
        'digest_time': str(schedule.digest_time),
        'look_ahead_days': schedule.look_ahead_days,
        'is_enabled': schedule.is_enabled,
    }

    form = NotificationScheduleForm(request.POST or None, instance=schedule)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            updated = form.save()
            AuditLog.record(
                organization=organization,
                user=request.user,
                action='update',
                model_name='NotificationSchedule',
                record_id=updated.pk,
                old_values=old_values,
                new_values={
                    'digest_day': updated.digest_day,
                    'digest_time': str(updated.digest_time),
                    'look_ahead_days': updated.look_ahead_days,
                    'is_enabled': updated.is_enabled,
                },
                description='Updated organization notification digest schedule.',
            )
        messages.success(request, 'Notification schedule updated successfully.')
        return redirect('notifications:notification_settings', organization_id=organization.id)

    return render(request, 'notifications/schedule_form.html', {
        'organization': organization,
        'form': form,
        'role': _get_navigation_role(request.user, organization),
    })


def _handle_contact_create(request, organization_id, form_class, title):
    organization = _get_managed_organization(request.user, organization_id)
    form = form_class(request.POST or None, organization=organization)

    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            contact = form.save()
            AuditLog.record(
                organization=organization,
                user=request.user,
                action='create',
                model_name='NotificationContact',
                record_id=contact.pk,
                new_values=_contact_snapshot(contact),
                description=f'Added {contact.get_level_display()} contact: {contact.email}',
            )
        messages.success(request, 'Notification contact added successfully.')
        return redirect('notifications:notification_settings', organization_id=organization.id)

    return render(request, 'notifications/contact_form.html', {
        'organization': organization,
        'form': form,
        'title': title,
        'role': _get_navigation_role(request.user, organization),
    })


@login_required
def org_contact_create(request, organization_id):
    return _handle_contact_create(
        request,
        organization_id,
        OrgNotificationContactForm,
        'Add Organization Contact',
    )


@login_required
def category_contact_create(request, organization_id):
    return _handle_contact_create(
        request,
        organization_id,
        CategoryNotificationContactForm,
        'Add Category Contact',
    )


@login_required
@require_http_methods(["GET", "POST"])
def contact_edit(request, organization_id, pk):
    organization = _get_managed_organization(request.user, organization_id)

    contact = get_object_or_404(
        NotificationContact.objects.select_related(
            'preference', 'category', 'renewal_item'
        ),
        pk=pk,
        organization=organization,
    )

    # Ensure a preference exists, including for older contacts.
    NotificationPreference.objects.get_or_create(contact=contact)

    # Refresh the contact so its preference relation is available.
    contact = NotificationContact.objects.select_related(
        'preference', 'category', 'renewal_item'
    ).get(
        pk=contact.pk,
        organization=organization,
    )

    if contact.level == 'item':
        form = ItemContactPreferenceForm(
            request.POST or None,
            instance=contact.preference,
        )

        if request.method == 'POST' and form.is_valid():
            with transaction.atomic():
                _lock_organization(organization.id)

                locked_contact = NotificationContact.objects.select_for_update().get(
                    pk=contact.pk,
                    organization=organization,
                )

                old_values = _contact_snapshot(locked_contact)
                preference = NotificationPreference.objects.select_for_update().get(
                    contact=locked_contact
                )

                for field_name in form._meta.fields:
                    if field_name in form.cleaned_data:
                        setattr(preference, field_name, form.cleaned_data[field_name])

                form.instance = preference
                updated_preference = form.save()

                updated_contact = NotificationContact.objects.select_related(
                    'preference', 'category', 'renewal_item'
                ).get(pk=locked_contact.pk)

                AuditLog.record(
                    organization=organization,
                    user=request.user,
                    action='update',
                    model_name='NotificationPreference',
                    record_id=updated_preference.pk,
                    old_values=old_values,
                    new_values=_contact_snapshot(updated_contact),
                    description=(
                        f'Updated notification preferences for '
                        f'{locked_contact.email}'
                    ),
                )

            messages.success(
                request,
                'Item notification preferences updated successfully.',
            )
            return redirect(
                'notifications:notification_settings',
                organization_id=organization.id,
            )

        return render(
            request,
            'notifications/item_contact_preference_form.html',
            {
                'form': form,
                'role': _get_navigation_role(request.user, organization),
                'organization': organization,
                'contact': contact,
            },
        )

    form_class = (
        OrgNotificationContactForm
        if contact.level == 'organization'
        else CategoryNotificationContactForm
    )

    form = form_class(
        request.POST or None,
        instance=contact,
        organization=organization,
    )

    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            # Lock the organization first to serialize changes to its
            # mandatory organization-level contact count.
            _lock_organization(organization.id)

            locked_contact = NotificationContact.objects.select_for_update().select_related(
                'preference', 'category', 'renewal_item'
            ).get(
                pk=contact.pk,
                organization=organization,
            )

            old_values = _contact_snapshot(locked_contact)

            for field_name in form._meta.fields:
                if field_name in form.cleaned_data:
                    setattr(locked_contact, field_name, form.cleaned_data[field_name])

            form.instance = locked_contact

            if (
                locked_contact.level == 'organization'
                and locked_contact.is_active
                and form.cleaned_data.get('is_active') is False
                and not _has_other_active_org_contact(
                    organization,
                    locked_contact.pk,
                )
            ):
                form.add_error(
                    'is_active',
                    'Each organization must have at least one active organization-level contact.',
                )
            else:
                updated = form.save()

                updated = NotificationContact.objects.select_related(
                    'preference', 'category', 'renewal_item'
                ).get(
                    pk=updated.pk,
                    organization=organization,
                )

                AuditLog.record(
                    organization=organization,
                    user=request.user,
                    action='update',
                    model_name='NotificationContact',
                    record_id=updated.pk,
                    old_values=old_values,
                    new_values=_contact_snapshot(updated),
                    description=(
                        f'Updated {updated.get_level_display()} contact: '
                        f'{updated.email}'
                    ),
                )

                messages.success(
                    request,
                    'Notification contact updated successfully.',
                )
                return redirect(
                    'notifications:notification_settings',
                    organization_id=organization.id,
                )

    return render(
        request,
        'notifications/contact_form.html',
        {
            'form': form,
            'role': _get_navigation_role(request.user, organization),
            'organization': organization,
            'contact': contact,
        },
    )

@login_required
@require_POST
def contact_toggle_status(request, organization_id, pk):
    organization = _get_managed_organization(request.user, organization_id)

    with transaction.atomic():
        _lock_organization(organization.id)

        contact = get_object_or_404(
            NotificationContact.objects.select_related('preference'),
            pk=pk,
            organization=organization,
        )

        if contact.level == 'item':
            messages.error(request, 'Item-level contacts are synchronized from the Renewal Item owner fields.')
            return redirect('notifications:notification_settings', organization_id=organization.id)

        if (
            contact.level == 'organization'
            and contact.is_active
            and not _has_other_active_org_contact(organization, contact.pk)
        ):
            messages.error(request, 'Each organization must have at least one active organization-level contact.')
            return redirect('notifications:notification_settings', organization_id=organization.id)

        old_values = _contact_snapshot(contact)
        contact.is_active = not contact.is_active
        contact.save(update_fields=['is_active'])

        AuditLog.record(
            organization=organization,
            user=request.user,
            action='update',
            model_name='NotificationContact',
            record_id=contact.pk,
            old_values=old_values,
            new_values=_contact_snapshot(contact),
            description=f'Toggled contact active status: {contact.email}',
        )

    messages.success(request, 'Notification contact status updated.')
    return redirect('notifications:notification_settings', organization_id=organization.id)

@login_required
@require_POST
def contact_delete(request, organization_id, pk):
    organization = _get_managed_organization(request.user, organization_id)

    with transaction.atomic():
        _lock_organization(organization.id)

        contact = get_object_or_404(
            NotificationContact.objects.select_related('preference'),
            pk=pk,
            organization=organization,
        )

        if contact.level == 'item':
            messages.error(request, 'Item-level contacts are managed via the Renewal Item owner fields.')
            return redirect('notifications:notification_settings', organization_id=organization.id)

        if (
            contact.level == 'organization'
            and contact.is_active
            and not _has_other_active_org_contact(organization, contact.pk)
        ):
            messages.error(request, 'Cannot delete the last active organization-level contact.')
            return redirect('notifications:notification_settings', organization_id=organization.id)

        old_values = _contact_snapshot(contact)
        contact_id = contact.pk
        email = contact.email

        AuditLog.record(
            organization=organization,
            user=request.user,
            action='delete',
            model_name='NotificationContact',
            record_id=contact_id,
            old_values=old_values,
            description=f'Deleted {contact.get_level_display()} contact: {email}',
        )
        contact.delete()

    messages.success(request, 'Notification contact deleted.')
    return redirect('notifications:notification_settings', organization_id=organization.id)

@login_required
def notification_logs(request, organization_id):
    organization = _get_managed_organization(request.user, organization_id)

    status_filter = request.GET.get('status', '').strip()
    logs = NotificationLog.objects.filter(organization=organization)
    valid_statuses = dict(NotificationLog.STATUS_CHOICES)
    if status_filter in valid_statuses:
        logs = logs.filter(status=status_filter)

    return render(request, 'notifications/logs.html', {
        'organization': organization,
        'logs': logs[:100],
        'role': _get_navigation_role(request.user, organization),
        'selected_status': status_filter,
        'status_choices': NotificationLog.STATUS_CHOICES,
    })


@login_required
def notification_queue(request, organization_id):
    organization = _get_managed_organization(request.user, organization_id)

    status_filter = request.GET.get('status', '').strip()
    type_filter = request.GET.get('type', '').strip()

    entries = NotificationQueue.objects.filter(
        organization=organization,
    ).select_related('contact', 'renewal_item')

    if status_filter in dict(NotificationQueue.STATUS_CHOICES):
        entries = entries.filter(status=status_filter)

    if type_filter in dict(NotificationQueue.TYPE_CHOICES):
        entries = entries.filter(notification_type=type_filter)

    return render(request, 'notifications/queue.html', {
        'organization': organization,
        'entries': entries[:100],
        'role': _get_navigation_role(request.user, organization),
        'selected_status': status_filter,
        'selected_type': type_filter,
        'status_choices': NotificationQueue.STATUS_CHOICES,
        'type_choices': NotificationQueue.TYPE_CHOICES,
    })
