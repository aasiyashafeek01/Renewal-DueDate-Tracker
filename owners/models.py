import uuid

from django.core.exceptions import ValidationError
from django.db import models

from accounts.phone_utils import normalize_mobile_number


def generate_owner_ref():
    return f'OWN-{uuid.uuid4().hex[:8].upper()}'


class OwnerType(models.Model):
    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='owner_types',
    )
    name = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'name'],
                name='uniq_owner_type_org_name',
            ),
        ]
        indexes = [
            models.Index(
                fields=['organization', 'is_active', 'name'],
                name='idx_ownertype_org_act_name',
            ),
        ]

    def clean(self):
        self.name = ' '.join((self.name or '').split())
        if not self.name:
            raise ValidationError({'name': 'Owner type name is required.'})
        if self.organization_id:
            duplicate = OwnerType.objects.filter(
                organization_id=self.organization_id,
                name__iexact=self.name,
            ).exclude(pk=self.pk)
            if duplicate.exists():
                raise ValidationError({
                    'name': 'An owner type with this name already exists in this organization.'
                })

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.name} ({self.organization.code})'


class Owner(models.Model):
    ALERT_TYPE_ALL = 1
    ALERT_TYPE_CATEGORY = 2
    ALERT_TYPE_ITEM = 3

    EMAIL_ALERT_TYPE_CHOICES = [
        (ALERT_TYPE_ALL, 'Single email containing all alerts'),
        (ALERT_TYPE_CATEGORY, 'Single email for each category'),
        (ALERT_TYPE_ITEM, 'Separate email for each item'),
    ]

    ALERT_FREQUENCY_CHOICES = [
        ('monthly', 'Monthly'),
        ('weekly', 'Weekly'),
        ('daily', 'Daily'),
    ]

    alert_frequency = models.CharField(
        max_length=10,
        choices=ALERT_FREQUENCY_CHOICES,
        default='weekly',
        help_text='How often this Owner should receive email alerts.',
    )

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='owners',
    )
    owner_ref = models.CharField(
        max_length=32,
        unique=True,
        blank=True,
    )
    name = models.CharField(max_length=255)
    owner_type = models.ForeignKey(
        OwnerType,
        on_delete=models.PROTECT,
        related_name='owners',
    )
    is_category_level_owner = models.BooleanField(
        default=False,
        help_text='Eligible to be assigned as a Company-level or Category-level owner.',
    )
    email_alert_type = models.PositiveSmallIntegerField(
        choices=EMAIL_ALERT_TYPE_CHOICES,
        default=ALERT_TYPE_ALL,
    )
    primary_email = models.EmailField()
    primary_mobile = models.CharField(max_length=20, blank=True)
    whatsapp_number = models.CharField(max_length=20, blank=True)
    secondary_email = models.EmailField(blank=True)
    secondary_mobile = models.CharField(max_length=20, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'owner_ref']
        indexes = [
            models.Index(
                fields=['organization', 'is_active', 'name'],
                name='idx_owner_org_act_name',
            ),
            models.Index(
                fields=['organization', 'owner_ref'],
                name='idx_owner_org_ref',
            ),
            models.Index(
                fields=['organization', 'primary_email'],
                name='idx_owner_org_email',
            ),
        ]

    @staticmethod
    def _normalize_optional_phone(value):
        normalized = normalize_mobile_number(value)
        return normalized or ''

    def clean(self):
        self.name = ' '.join((self.name or '').split())
        self.primary_email = (self.primary_email or '').strip().lower()
        self.secondary_email = (self.secondary_email or '').strip().lower()
        self.owner_ref = (self.owner_ref or '').strip().upper()

        if not self.name:
            raise ValidationError({'name': 'Owner name is required.'})

        if not self.primary_email:
            raise ValidationError({'primary_email': 'Primary email is required.'})

        errors = {}
        for field_name in ('primary_mobile', 'whatsapp_number', 'secondary_mobile'):
            raw_val = getattr(self, field_name, '')
            try:
                setattr(self, field_name, self._normalize_optional_phone(raw_val))
            except ValidationError as exc:
                errors[field_name] = exc.messages

        if errors:
            raise ValidationError(errors)

        if self.owner_type_id and self.organization_id:
            if self.owner_type.organization_id != self.organization_id:
                raise ValidationError({
                    'owner_type': 'Selected owner type must belong to the same organization.'
                })
            if self._state.adding and not self.owner_type.is_active:
                raise ValidationError({
                    'owner_type': 'Selected owner type is inactive.'
                })

    def save(self, *args, **kwargs):
        if not self.owner_ref:
            while True:
                candidate = generate_owner_ref()
                if not Owner.objects.filter(owner_ref=candidate).exists():
                    self.owner_ref = candidate
                    break
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.name} ({self.owner_ref})'


class OrganizationOwner(models.Model):
    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='company_owners',
    )
    owner = models.ForeignKey(
        Owner,
        on_delete=models.PROTECT,
        related_name='organization_assignments',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['owner__name']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'owner'],
                name='uniq_org_company_owner',
            ),
        ]

    def clean(self):
        if self.owner_id and self.organization_id:
            if self.owner.organization_id != self.organization_id:
                raise ValidationError({
                    'owner': 'Company-level owner must belong to this organization.'
                })
            if not self.owner.is_category_level_owner:
                raise ValidationError({
                    'owner': 'Company-level owner must have Category Level Owner enabled.'
                })
            if self._state.adding and not self.owner.is_active:
                raise ValidationError({
                    'owner': 'Inactive owners cannot be newly assigned as company-level owners.'
                })

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.organization.code} -> {self.owner}'


class CategoryOwner(models.Model):
    MAX_OWNERS_PER_CATEGORY = 3

    category = models.ForeignKey(
        'tracker.Category',
        on_delete=models.CASCADE,
        related_name='category_owners',
    )
    owner = models.ForeignKey(
        Owner,
        on_delete=models.PROTECT,
        related_name='category_assignments',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['owner__name']
        constraints = [
            models.UniqueConstraint(
                fields=['category', 'owner'],
                name='uniq_category_owner',
            ),
        ]

    def clean(self):
        if self.owner_id and self.category_id:
            if self.owner.organization_id != self.category.organization_id:
                raise ValidationError({
                    'owner': 'Category-level owner must belong to the same organization.'
                })

            if not self.owner.is_category_level_owner:
                raise ValidationError({
                    'owner': 'Category-level owner must have Category Level Owner enabled.'
                })

            if self._state.adding and not self.owner.is_active:
                raise ValidationError({
                    'owner': 'Inactive owners cannot be assigned to a category.'
                })

            # Count only active assignments towards the maximum of three.
            existing_count = (
                CategoryOwner.objects
                .filter(
                    category_id=self.category_id,
                    owner__is_active=True,
                )
                .exclude(pk=self.pk)
                .count()
            )

            if self.owner.is_active and existing_count >= self.MAX_OWNERS_PER_CATEGORY:
                raise ValidationError({
                    'owner': (
                        f'A category cannot have more than '
                        f'{self.MAX_OWNERS_PER_CATEGORY} active owners.'
                    )
                })

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.category.name} -> {self.owner}'
