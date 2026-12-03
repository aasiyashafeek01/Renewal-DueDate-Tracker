import uuid

from django.conf import settings
from django.db import models
from django.core.exceptions import ValidationError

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
        ordering = ['name']

    def __str__(self):
        return f'{self.organization.name} - {self.name}'

class RenewalItem(models.Model):

    STATUS_CHOICES = [
        ('active', 'Active'),
        ('renewed', 'Renewed'),
        ('cancelled', 'Cancelled'),
        ('expired', 'Expired'),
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


    def clean(self):
        super().clean()

        if self.category_id and self.organization_id:
            if self.category.organization_id != self.organization_id:
                raise ValidationError({
                    'category': 'The selected category must belong to this organization.'
                })

        if self.previous_version_id and self.organization_id:
            if self.previous_version.organization_id != self.organization_id:
                raise ValidationError({
                    'previous_version': 'The previous version must belong to the same organization.'
                })


    def __str__(self):
        return self.item_name

class RenewalHistory(models.Model):

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='renewal_history'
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

    # Snapshot of the previous record
    item_name = models.CharField(max_length=200)
    reference_number = models.CharField(max_length=100, blank=True)
    category_name = models.CharField(max_length=100)
    previous_issue_date = models.DateField(null=True, blank=True)
    previous_due_date = models.DateField()
    previous_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True
    )
    currency = models.CharField(max_length=3, default='INR')

    renewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    renewed_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.item_name} - Renewal History'

class AuditLog(models.Model):

    ACTION_CHOICES = [
        ('create', 'Created'),
        ('update', 'Updated'),
        ('delete', 'Deleted'),
        ('renew', 'Renewed'),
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

    def __str__(self):
        return f'{self.action} - {self.model_name} - {self.record_id}'