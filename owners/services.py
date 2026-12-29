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
    pref, _ = NotificationPreference.objects.get_or_create(
        contact=contact,
        defaults={
            'grouping': target_grouping,
            'frequency': owner.alert_frequency,
            'is_enabled': True,
        },
    )

    changed_fields = []

    if pref.grouping != target_grouping:
        pref.grouping = target_grouping
        changed_fields.append('grouping')

    if pref.frequency != owner.alert_frequency:
        pref.frequency = owner.alert_frequency
        changed_fields.append('frequency')

    if changed_fields:
        pref.save(update_fields=changed_fields)

    return contact


def sync_organization_owners(organization, owners):
    owners_list = list(owners)

    if not owners_list:
        raise ValidationError(
            'At least one active Company-level Owner is required.'
        )

    for owner in owners_list:
        if owner.organization_id != organization.id:
            raise ValidationError(
                'Company-level owner must belong to this organization.'
            )
        if not owner.is_active:
            raise ValidationError(
                'Inactive owners cannot be assigned at company level.'
            )
        if not owner.is_category_level_owner:
            raise ValidationError(
                'Company-level owner must have Category Level Owner enabled.'
            )

    selected_owner_ids = {owner.id for owner in owners_list}

    with transaction.atomic():
        previous_emails = set(
            OrganizationOwner.objects.filter(
                organization=organization,
                owner__is_active=True,
            ).values_list('owner__primary_email', flat=True)
        )

        new_emails = {
            (owner.primary_email or '').strip().lower()
            for owner in owners_list
            if owner.primary_email
        }

        # Preserve assignments belonging to inactive Owners.
        OrganizationOwner.objects.filter(
            organization=organization,
            owner__is_active=True,
        ).exclude(
            owner_id__in=selected_owner_ids,
        ).delete()

        for owner in owners_list:
            OrganizationOwner.objects.get_or_create(
                organization=organization,
                owner=owner,
            )
            _ensure_contact_and_preference(
                organization=organization,
                level='organization',
                owner=owner,
            )

        removed_emails = previous_emails - new_emails

        for email in removed_emails:
            normalized_email = (email or '').strip().lower()
            if normalized_email:
                NotificationContact.objects.filter(
                    organization=organization,
                    level='organization',
                    email=normalized_email,
                ).update(is_active=False)

def sync_category_owners(category, owners):
    owners_list = list(owners)

    if len(owners_list) > CategoryOwner.MAX_OWNERS_PER_CATEGORY:
        raise ValidationError(
            f'A category cannot have more than '
            f'{CategoryOwner.MAX_OWNERS_PER_CATEGORY} owners.'
        )

    for owner in owners_list:
        if owner.organization_id != category.organization_id:
            raise ValidationError(
                'Category-level owner must belong to this organization.'
            )
        if not owner.is_active:
            raise ValidationError(
                'Inactive owners cannot be assigned to a category.'
            )
        if not owner.is_category_level_owner:
            raise ValidationError(
                'Category-level owner must have Category Level Owner enabled.'
            )

    selected_owner_ids = {owner.id for owner in owners_list}

    with transaction.atomic():
        # Only replace active assignments. Preserve inactive Owners' assignments.
        previous_emails = set(
            CategoryOwner.objects.filter(
                category=category,
                owner__is_active=True,
            ).values_list('owner__primary_email', flat=True)
        )

        new_emails = {
            (owner.primary_email or '').strip().lower()
            for owner in owners_list
            if owner.primary_email
        }

        CategoryOwner.objects.filter(
            category=category,
            owner__is_active=True,
        ).exclude(
            owner_id__in=selected_owner_ids,
        ).delete()

        for owner in owners_list:
            CategoryOwner.objects.get_or_create(
                category=category,
                owner=owner,
            )
            _ensure_contact_and_preference(
                organization=category.organization,
                level='category',
                category=category,
                owner=owner,
            )

        removed_emails = previous_emails - new_emails

        for removed_email in removed_emails:
            normalized_email = (removed_email or '').strip().lower()

            if not normalized_email:
                continue

            still_assigned = CategoryOwner.objects.filter(
                category=category,
                owner__is_active=True,
                owner__primary_email__iexact=normalized_email,
            ).exists()

            if not still_assigned:
                NotificationContact.objects.filter(
                    organization=category.organization,
                    level='category',
                    category=category,
                    email__iexact=normalized_email,
                ).update(is_active=False)

def sync_owner_updates_to_notifications(owner, previous_email=None):
    old_email = (
        previous_email if previous_email is not None
        else owner.primary_email
    )
    old_email = (old_email or '').strip().lower()
    new_email = (owner.primary_email or '').strip().lower()

    with transaction.atomic():
        # Organization-level notifications
        has_organization_assignment = OrganizationOwner.objects.filter(
            organization=owner.organization,
            owner=owner,
        ).exists()

        if has_organization_assignment:
            if old_email and (
                old_email != new_email or not owner.is_active
            ):
                another_active_owner = OrganizationOwner.objects.filter(
                    organization=owner.organization,
                    owner__is_active=True,
                    owner__primary_email__iexact=old_email,
                ).exclude(owner=owner).exists()

                if not another_active_owner:
                    NotificationContact.objects.filter(
                        organization=owner.organization,
                        level='organization',
                        email=old_email,
                    ).update(is_active=False)

            if owner.is_active:
                _ensure_contact_and_preference(
                    organization=owner.organization,
                    level='organization',
                    owner=owner,
                )

        # Category-level notifications
        category_assignments = (
            CategoryOwner.objects
            .filter(owner=owner)
            .select_related('category')
        )

        for assignment in category_assignments:
            category = assignment.category

            if old_email and (
                old_email != new_email or not owner.is_active
            ):
                another_active_owner = CategoryOwner.objects.filter(
                    category=category,
                    owner__is_active=True,
                    owner__primary_email__iexact=old_email,
                ).exclude(owner=owner).exists()

                if not another_active_owner:
                    NotificationContact.objects.filter(
                        organization=owner.organization,
                        level='category',
                        category=category,
                        email=old_email,
                    ).update(is_active=False)

            if owner.is_active:
                _ensure_contact_and_preference(
                    organization=owner.organization,
                    level='category',
                    category=category,
                    owner=owner,
                )

        # Document/item-level notifications
        items = owner.renewal_items.filter(
            organization=owner.organization,
        )

        if owner.is_active:
            for item in items:
                item.owner_name = owner.name
                item.owner_email = new_email
                item.save(update_fields=['owner_name', 'owner_email'])

                if old_email and old_email != new_email:
                    NotificationContact.objects.filter(
                        organization=owner.organization,
                        level='item',
                        renewal_item=item,
                        email=old_email,
                    ).update(is_active=False)

                _ensure_contact_and_preference(
                    organization=owner.organization,
                    level='item',
                    renewal_item=item,
                    owner=owner,
                )

        else:
            # Preserve historical item owner details.
            # Stop notifications for this owner's items.
            item_ids = list(items.values_list('id', flat=True))

            if item_ids:
                NotificationContact.objects.filter(
                    organization=owner.organization,
                    level='item',
                    renewal_item_id__in=item_ids,
                ).update(is_active=False)

def add_category_owner(category, owner):
    """
    Add one owner to a category without replacing existing assignments.
    Lock the category to protect the three-active-owner limit.
    """
    from tracker.models import Category

    with transaction.atomic():
        locked_category = Category.objects.select_for_update().get(
            pk=category.pk
        )

        if owner.organization_id != locked_category.organization_id:
            raise ValidationError(
                'Owner must belong to the same organization as the category.'
            )

        if not owner.is_active:
            raise ValidationError(
                'Inactive owners cannot be assigned to a category.'
            )

        if not owner.is_category_level_owner:
            raise ValidationError(
                'Only owners eligible for category-level ownership can be assigned.'
            )

        if CategoryOwner.objects.filter(
            category=locked_category,
            owner=owner,
        ).exists():
            raise ValidationError(
                'This owner is already assigned to the category.'
            )

        active_count = CategoryOwner.objects.filter(
            category=locked_category,
            owner__is_active=True,
        ).count()

        if active_count >= CategoryOwner.MAX_OWNERS_PER_CATEGORY:
            raise ValidationError(
                'This category already has the maximum of 3 active owners.'
            )

        assignment = CategoryOwner.objects.create(
            category=locked_category,
            owner=owner,
        )

        _ensure_contact_and_preference(
            organization=locked_category.organization,
            level='category',
            category=locked_category,
            owner=owner,
        )

        return assignment