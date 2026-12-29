import json
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction


def _to_json_compatible(data):
    """Convert model field dictionaries (UUID, Decimal, date, etc.) to JSON-safe dicts."""
    if data is None:
        return None
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


class Category(models.Model):

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='categories'
    )

    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)

    default_alert_days = models.PositiveIntegerField(default=30)

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'name'],
                name='unique_category_per_organization'
            )
        ]
        indexes = [
            models.Index(
                fields=['organization', 'is_active'],
                name='idx_cat_org_active',
            ),
        ]
        ordering = ['name']

    def clean(self):
        super().clean()
        if self.name is not None:
            self.name = self.name.strip()

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.organization.name} - {self.name}'


class RenewalItem(models.Model):
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('expired', 'Expired'),
        ('cancelled', 'Cancelled'),
    ]

    # Unique identifier for each record
    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )

    # Organisation and category
    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='renewal_items'
    )

    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name='renewal_items'
    )

    # Basic item information
    item_name = models.CharField(max_length=200)
    reference_number = models.CharField(max_length=100, blank=True)

    # Dates
    issue_date = models.DateField(null=True, blank=True)
    due_date = models.DateField()

    # Additional information
    issuing_authority = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)

    # Item-level owner details
    owner = models.ForeignKey(
        'owners.Owner',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='renewal_items',
    )
    owner_name = models.CharField(max_length=150, blank=True)
    owner_email = models.EmailField(blank=True)

    # Renewal cost
    renewal_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True
    )

    currency = models.CharField(max_length=3, default='INR')

    # Record status
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='active'
    )

    # Record creation and modification
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_renewal_items'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    previous_version = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='next_versions'
    )

    class Meta:
        ordering = ['due_date']
        indexes = [
            models.Index(
                fields=['organization', 'status', 'due_date'],
                name='idx_item_org_status_due',
            ),
            models.Index(
                fields=['organization', 'category', 'due_date'],
                name='idx_item_org_cat_due',
            ),
            models.Index(
                fields=['organization', 'due_date'],
                name='idx_item_org_due',
            ),
        ]

    def _normalize_fields(self, fields_to_normalize=None):
        """Normalize string and email fields (optionally scoped to update_fields)."""
        if (
                fields_to_normalize is None
                or {'owner', 'owner_id'}.intersection(fields_to_normalize)
        ) and self.owner_id:
            if self.owner.is_active:
                self.owner_name = self.owner.name
                self.owner_email = self.owner.primary_email

        if fields_to_normalize is None or 'item_name' in fields_to_normalize:
            if self.item_name is not None:
                self.item_name = self.item_name.strip()
        if fields_to_normalize is None or 'reference_number' in fields_to_normalize:
            if self.reference_number is not None:
                self.reference_number = self.reference_number.strip()
        if fields_to_normalize is None or 'owner_name' in fields_to_normalize:
            if self.owner_name is not None:
                self.owner_name = self.owner_name.strip()
        if fields_to_normalize is None or 'owner_email' in fields_to_normalize:
            if self.owner_email is not None:
                self.owner_email = self.owner_email.strip().lower()
        if fields_to_normalize is None or 'currency' in fields_to_normalize:
            if self.currency:
                self.currency = self.currency.strip().upper()
            else:
                self.currency = 'INR'

    def _validate_invariants(self, fields_to_check=None):
        """
        Validate cross-organization integrity and non-negative cost.

        Field-level validation (e.g. EmailField format, max_length, blank checks)
        is handled by forms and service-layer full_clean() calls; model-level
        validation focuses on relational/domain invariants.
        """
        check_category = (
            fields_to_check is None
            or bool({'category', 'category_id', 'organization', 'organization_id'}.intersection(fields_to_check))
        )
        if check_category and self.category_id and self.organization_id:
            if self.category.organization_id != self.organization_id:
                raise ValidationError({
                    'category': 'The selected category must belong to this organization.'
                })

        check_prev = (
            fields_to_check is None
            or bool({'previous_version', 'previous_version_id', 'organization', 'organization_id'}.intersection(fields_to_check))
        )
        if check_prev and self.previous_version_id and self.organization_id:
            if self.previous_version.organization_id != self.organization_id:
                raise ValidationError({
                    'previous_version': 'The previous version must belong to the same organization.'
                })

        check_cost = fields_to_check is None or 'renewal_cost' in fields_to_check
        if check_cost and self.renewal_cost is not None and self.renewal_cost < Decimal('0.00'):
            raise ValidationError({
                'renewal_cost': 'Renewal cost cannot be negative.'
            })

        check_owner = (
            fields_to_check is None
            or bool({'owner', 'owner_id', 'organization', 'organization_id'}.intersection(fields_to_check))
        )
        if check_owner and self.owner_id and self.organization_id:
            if self.owner.organization_id != self.organization_id:
                raise ValidationError({
                    'owner': 'Selected owner must belong to this organization.'
                })
            if not self.owner.is_active:
                if self._state.adding:
                    raise ValidationError({
                        'owner': 'Inactive owners cannot be assigned to new items.'
                    })
                previous_owner_id = (
                    RenewalItem.objects
                    .filter(pk=self.pk)
                    .values_list('owner_id', flat=True)
                    .first()
                )
                if previous_owner_id != self.owner_id:
                    raise ValidationError({
                        'owner': 'Inactive owners cannot be newly assigned to items.'
                    })

    def clean(self):
        super().clean()
        self._normalize_fields()
        self._validate_invariants()

    def _sync_owner_contact(self):
        """
        Keep item-level NotificationContact synchronized with RenewalItem owner fields.

        RenewalItem (owner_name, owner_email) is the single source of truth;
        NotificationContact is strictly downstream and never overwrites RenewalItem.
        """
        from notifications.models import (
            NotificationContact,
            NotificationPreference,
            build_contact_scope_key,
        )
        from owners.services import grouping_for_owner

        item_contacts = NotificationContact.objects.filter(
            organization_id=self.organization_id,
            level='item',
            renewal_item_id=self.pk,
        )

        if self.owner_id and not self.owner.is_active:
            item_contacts.filter(is_active=True).update(is_active=False)
            return

        if not self.owner_email:
            item_contacts.filter(is_active=True).update(is_active=False)
            return

        # Deactivate any stale contacts for previous owner emails on this item
        item_contacts.filter(is_active=True).exclude(email=self.owner_email).update(
            is_active=False
        )

        target_name = self.owner_name or ''
        scope_key = build_contact_scope_key(
            self.organization_id,
            'item',
            None,
            self.pk,
            self.owner_email,
        )
        existing = item_contacts.filter(scope_key=scope_key).first()
        if existing:
            dirty_fields = []
            if existing.name != target_name:
                existing.name = target_name
                dirty_fields.append('name')
            if not existing.is_active:
                existing.is_active = True
                dirty_fields.append('is_active')
            if dirty_fields:
                existing.save(update_fields=dirty_fields)
            contact = existing
        else:
            contact = NotificationContact(
                organization_id=self.organization_id,
                level='item',
                renewal_item=self,
                name=target_name,
                email=self.owner_email,
                is_active=True,
            )
            contact.save()

        if self.owner_id:
            target_grouping = grouping_for_owner(self.owner)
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

    def save(self, *args, sync_contact=True, **kwargs):
        update_fields = kwargs.get('update_fields')

        if update_fields is not None:
            fields_set = set(update_fields)

            relationship_fields = {
                'category', 'category_id',
                'previous_version', 'previous_version_id',
                'owner', 'owner_id',
                'organization', 'organization_id',
            }

            # Normalize only fields included in this update.
            self._normalize_fields(fields_set)

            # Validate relationships only when a relationship changes.
            if fields_set.intersection(relationship_fields):
                self._validate_invariants(fields_set)
            elif 'renewal_cost' in fields_set:
                self._validate_invariants(fields_set)

            should_sync = sync_contact and bool(
                {
                    'owner', 'owner_id',
                    'owner_name', 'owner_email',
                    'organization', 'organization_id',
                }.intersection(fields_set)
            )
        else:
            self.clean()
            should_sync = sync_contact

        with transaction.atomic():
            super().save(*args, **kwargs)

            if should_sync:
                self._sync_owner_contact()

    def to_snapshot_dict(self):
        return _to_json_compatible({
            'id': self.id,
            'organization_id': self.organization_id,
            'category_id': self.category_id,
            'category_name': self.category.name if self.category_id else '',
            'item_name': self.item_name,
            'reference_number': self.reference_number,
            'issue_date': self.issue_date,
            'due_date': self.due_date,
            'issuing_authority': self.issuing_authority,
            'description': self.description,
            'owner_id': self.owner_id,
            'owner_ref': self.owner.owner_ref if self.owner_id else '',
            'owner_name': self.owner_name,
            'owner_email': self.owner_email,
            'renewal_cost': self.renewal_cost,
            'currency': self.currency,
            'status': self.status,
            'previous_version_id': self.previous_version_id,
        })

    def __str__(self):
        return self.item_name


class RenewalHistory(models.Model):

    ACTION_CHOICES = [
        ('renew', 'Renewed'),
        ('edit', 'Edited'),
        ('delete', 'Deleted'),
        ('cancel', 'Cancelled'),
    ]

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='renewal_history'
    )

    action = models.CharField(
        max_length=20,
        choices=ACTION_CHOICES,
        default='renew'
    )

    original_item = models.ForeignKey(
        RenewalItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='history_entries'
    )

    renewed_to = models.ForeignKey(
        RenewalItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='previous_history_entries'
    )

    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='renewal_history'
    )

    # Snapshot of the previous record
    item_name = models.CharField(max_length=200)
    reference_number = models.CharField(max_length=100, blank=True)
    category_name = models.CharField(max_length=100)
    previous_issue_date = models.DateField(null=True, blank=True)
    previous_due_date = models.DateField()
    issuing_authority = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True, default='')
    owner_name = models.CharField(max_length=150, blank=True)
    owner_email = models.EmailField(blank=True)
    previous_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True
    )
    currency = models.CharField(max_length=3, default='INR')
    previous_status = models.CharField(
        max_length=20,
        choices=RenewalItem.STATUS_CHOICES,
        blank=True
    )
    notes = models.TextField(blank=True, default='')

    renewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    renewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-renewed_at']
        indexes = [
            models.Index(
                fields=['organization', '-renewed_at'],
                name='idx_hist_org_date',
            ),
            models.Index(
                fields=['original_item', '-renewed_at'],
                name='idx_hist_item_date',
            ),
        ]

    @classmethod
    def capture_from_item(
        cls,
        item,
        action='renew',
        actor=None,
        renewed_to=None,
        notes='',
    ):
        return cls.objects.create(
            organization=item.organization,
            action=action,
            original_item=item,
            renewed_to=renewed_to,
            category=item.category,
            item_name=item.item_name,
            reference_number=item.reference_number,
            category_name=item.category.name if item.category_id else '',
            previous_issue_date=item.issue_date,
            previous_due_date=item.due_date,
            issuing_authority=item.issuing_authority,
            description=item.description,
            owner_name=item.owner_name,
            owner_email=item.owner_email,
            previous_cost=item.renewal_cost,
            currency=item.currency,
            previous_status=item.status,
            notes=notes,
            renewed_by=actor,
        )

    def __str__(self):
        return f'{self.item_name} - {self.get_action_display()}'


class AuditLog(models.Model):

    ACTION_CHOICES = [
        ('create', 'Created'),
        ('update', 'Updated'),
        ('delete', 'Deleted'),
        ('renew', 'Renewed'),
        ('cancel', 'Cancelled'),
    ]

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='audit_logs'
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs'
    )

    action = models.CharField(
        max_length=20,
        choices=ACTION_CHOICES
    )

    model_name = models.CharField(max_length=100)
    record_id = models.CharField(max_length=100)

    old_values = models.JSONField(null=True, blank=True)
    new_values = models.JSONField(null=True, blank=True)

    description = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['organization', '-created_at'],
                name='idx_audit_org_created',
            ),
            models.Index(
                fields=['organization', 'model_name', 'record_id'],
                name='idx_audit_org_model_rec',
            ),
        ]

    @classmethod
    def record(
        cls,
        *,
        organization,
        user,
        action,
        model_name,
        record_id,
        old_values=None,
        new_values=None,
        description='',
    ):
        return cls.objects.create(
            organization=organization,
            user=user,
            action=action,
            model_name=model_name,
            record_id=str(record_id),
            old_values=_to_json_compatible(old_values),
            new_values=_to_json_compatible(new_values),
            description=description,
        )

    def __str__(self):
        return f'{self.action} - {self.model_name} - {self.record_id}'