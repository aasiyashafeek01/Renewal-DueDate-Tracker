from django.core.exceptions import ValidationError
from django.db import transaction

from notifications.models import (
    NotificationContact,
    NotificationPreference,
    build_contact_scope_key,
)

from .models import CategoryOwner, OrganizationOwner


ALERT_TYPE_TO_GROUPING = {
    1: 'all',
    2: 'category',
    3: 'item',
}


def grouping_for_owner(owner):
    if owner is None:
        return 'all'
    return ALERT_TYPE_TO_GROUPING.get(owner.email_alert_type, 'all')


def _ensure_contact_and_preference(*, organization, level, owner, category=None, renewal_item=None):
    email = (owner.primary_email or '').strip().lower()
    if not email:
        return None

    scope_key = build_contact_scope_key(
        organization_id=organization.id,
        level=level,
        category_id=category.id if category else None,
        renewal_item_id=renewal_item.id if renewal_item else None,
        email=email,
    )
    contact, created = NotificationContact.objects.get_or_create(
        scope_key=scope_key,
        defaults={
            'organization': organization,
            'level': level,
            'category': category,
            'renewal_item': renewal_item,
            'name': owner.name,
            'email': email,
            'is_active': owner.is_active,
        },
    )
    if not created:
        changed = []
        if contact.name != owner.name:
            contact.name = owner.name
            changed.append('name')
        if contact.is_active != owner.is_active:
            contact.is_active = owner.is_active
            changed.append('is_active')
        if changed:
            contact.save(update_fields=changed)

    target_grouping = grouping_for_owner(owner)
    pref, pref_created = NotificationPreference.objects.get_or_create(
        contact=contact,
        defaults={
            'grouping': target_grouping,
            'frequency': 'weekly',
            'is_enabled': True,
        },
    )
    if not pref_created and pref.grouping != target_grouping:
        pref.grouping = target_grouping
        pref.save(update_fields=['grouping'])

    return contact


def sync_organization_owners(organization, owners):
    owners_list = list(owners)
    if not owners_list:
        raise ValidationError('At least one active Company-level Owner is required.')

    for owner in owners_list:
        if owner.organization_id != organization.id:
            raise ValidationError('Company-level owner must belong to this organization.')
        if not owner.is_active:
            raise ValidationError('Inactive owners cannot be assigned at company level.')
        if not owner.is_category_level_owner:
            raise ValidationError('Company-level owner must have Category Level Owner enabled.')

    with transaction.atomic():
        previous_owner_emails = set(
            OrganizationOwner.objects
            .filter(organization=organization)
            .values_list('owner__primary_email', flat=True)
        )
        new_owner_emails = {
            (o.primary_email or '').strip().lower()
            for o in owners_list
            if o.primary_email
        }

        OrganizationOwner.objects.filter(organization=organization).delete()
        for owner in owners_list:
            OrganizationOwner.objects.create(organization=organization, owner=owner)
            _ensure_contact_and_preference(
                organization=organization,
                level='organization',
                owner=owner,
            )

        removed_emails = previous_owner_emails - new_owner_emails
        for removed_email in removed_emails:
            removed_norm = (removed_email or '').strip().lower()
            if not removed_norm:
                continue
            active_remaining = NotificationContact.objects.filter(
                organization=organization,
                level='organization',
                is_active=True,
            ).exclude(email=removed_norm).count()
            if active_remaining >= 1:
                NotificationContact.objects.filter(
                    organization=organization,
                    level='organization',
                    email=removed_norm,
                ).update(is_active=False)


def sync_category_owners(category, owners):
    owners_list = list(owners)
    if len(owners_list) > CategoryOwner.MAX_OWNERS_PER_CATEGORY:
        raise ValidationError(
            f'A category cannot have more than {CategoryOwner.MAX_OWNERS_PER_CATEGORY} owners.'
        )

    for owner in owners_list:
        if owner.organization_id != category.organization_id:
            raise ValidationError('Category-level owner must belong to this organization.')
        if not owner.is_active:
            raise ValidationError('Inactive owners cannot be assigned to a category.')
        if not owner.is_category_level_owner:
            raise ValidationError('Category-level owner must have Category Level Owner enabled.')

    with transaction.atomic():
        previous_emails = set(
            CategoryOwner.objects
            .filter(category=category)
            .values_list('owner__primary_email', flat=True)
        )
        new_emails = {
            (o.primary_email or '').strip().lower()
            for o in owners_list
            if o.primary_email
        }

        CategoryOwner.objects.filter(category=category).delete()
        for owner in owners_list:
            CategoryOwner.objects.create(category=category, owner=owner)
            _ensure_contact_and_preference(
                organization=category.organization,
                level='category',
                category=category,
                owner=owner,
            )

        removed_emails = previous_emails - new_emails
        for removed_email in removed_emails:
            removed_norm = (removed_email or '').strip().lower()
            if removed_norm:
                NotificationContact.objects.filter(
                    organization=category.organization,
                    level='category',
                    category=category,
                    email=removed_norm,
                ).update(is_active=False)


def sync_owner_updates_to_notifications(owner, previous_email=None):
    old_email = (previous_email or owner.primary_email or '').strip().lower()
    new_email = (owner.primary_email or '').strip().lower()

    with transaction.atomic():
        if OrganizationOwner.objects.filter(organization=owner.organization, owner=owner).exists():
            if old_email and old_email != new_email:
                NotificationContact.objects.filter(
                    organization=owner.organization,
                    level='organization',
                    email=old_email,
                ).update(is_active=False)
            _ensure_contact_and_preference(
                organization=owner.organization,
                level='organization',
                owner=owner,
            )

        for cat_assign in CategoryOwner.objects.filter(owner=owner).select_related('category'):
            if old_email and old_email != new_email:
                NotificationContact.objects.filter(
                    organization=owner.organization,
                    level='category',
                    category=cat_assign.category,
                    email=old_email,
                ).update(is_active=False)
            _ensure_contact_and_preference(
                organization=owner.organization,
                level='category',
                category=cat_assign.category,
                owner=owner,
            )

        # Preserve historical owner_name/owner_email on inactive owners; only deactivate item contacts.
        if owner.is_active:
            for item in owner.renewal_items.filter(organization=owner.organization):
                item.owner_name = owner.name
                item.owner_email = new_email
                item.save(update_fields=['owner_name', 'owner_email'])
                contact = NotificationContact.objects.filter(
                    organization=owner.organization,
                    level='item',
                    renewal_item=item,
                    email=new_email,
                ).first()
                if contact:
                    pref, _ = NotificationPreference.objects.get_or_create(
                        contact=contact,
                        defaults={
                            'grouping': grouping_for_owner(owner),
                            'frequency': 'weekly',
                            'is_enabled': True,
                        },
                    )
                    target_grouping = grouping_for_owner(owner)
                    if pref.grouping != target_grouping:
                        pref.grouping = target_grouping
                        pref.save(update_fields=['grouping'])
        else:
            item_ids = list(
                owner.renewal_items.filter(organization=owner.organization).values_list('id', flat=True)
            )
            if item_ids:
                NotificationContact.objects.filter(
                    organization=owner.organization,
                    level='item',
                    renewal_item_id__in=item_ids,
                ).update(is_active=False)
