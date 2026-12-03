from django.db import models
from django.core.exceptions import ValidationError

class NotificationContact(models.Model):

    CONTACT_LEVELS = [
        ('organization', 'Organization'),
        ('category', 'Category'),
        ('item', 'Item'),
    ]

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='notification_contacts'
    )

    level = models.CharField(
        max_length=20,
        choices=CONTACT_LEVELS
    )

    category = models.ForeignKey(
        'tracker.Category',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='notification_contacts'
    )

    renewal_item = models.ForeignKey(
        'tracker.RenewalItem',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='notification_contacts'
    )

    name = models.CharField(max_length=150)
    email = models.EmailField()

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.name} - {self.email}'


    def clean(self):
        super().clean()

        if self.level == 'organization':
            if self.category_id or self.renewal_item_id:
                raise ValidationError(
                    'Organization-level contacts cannot be linked to a category or item.'
                )

        elif self.level == 'category':
            if not self.category_id:
                raise ValidationError(
                    'Category-level contacts must be linked to a category.'
                )

            if self.renewal_item_id:
                raise ValidationError(
                    'Category-level contacts cannot be linked to an individual item.'
                )

            if self.category.organization_id != self.organization_id:
                raise ValidationError(
                    'The category must belong to the selected organization.'
                )

        elif self.level == 'item':
            if not self.renewal_item_id:
                raise ValidationError(
                    'Item-level contacts must be linked to a renewal item.'
                )

            if self.category_id:
                raise ValidationError(
                    'Item-level contacts should be linked directly to an item, not a category.'
                )

            if self.renewal_item.organization_id != self.organization_id:
                raise ValidationError(
                    'The renewal item must belong to the selected organization.'
                )


class NotificationPreference(models.Model):

    FREQUENCY_CHOICES = [
        ('daily', 'Daily'),
        ('weekly', 'Weekly'),
        ('monthly', 'Monthly'),
    ]

    GROUPING_CHOICES = [
        ('all', 'All alerts in one email'),
        ('category', 'One email per category'),
        ('item', 'Separate email per item'),
    ]

    contact = models.OneToOneField(
        NotificationContact,
        on_delete=models.CASCADE,
        related_name='preference'
    )

    frequency = models.CharField(
        max_length=10,
        choices=FREQUENCY_CHOICES,
        default='weekly'
    )

    grouping = models.CharField(
        max_length=10,
        choices=GROUPING_CHOICES,
        default='all'
    )

    is_enabled = models.BooleanField(default=True)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.contact.email} - {self.frequency}'

class NotificationSchedule(models.Model):

    DAYS_OF_WEEK = [
        ('monday', 'Monday'),
        ('tuesday', 'Tuesday'),
        ('wednesday', 'Wednesday'),
        ('thursday', 'Thursday'),
        ('friday', 'Friday'),
        ('saturday', 'Saturday'),
        ('sunday', 'Sunday'),
    ]

    organization = models.OneToOneField(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='notification_schedule'
    )

    digest_day = models.CharField(
        max_length=10,
        choices=DAYS_OF_WEEK,
        default='sunday'
    )

    digest_time = models.TimeField(default='08:00')

    look_ahead_days = models.PositiveIntegerField(default=30)

    is_enabled = models.BooleanField(default=True)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.organization.name} - Weekly Digest'

class NotificationQueue(models.Model):

    TYPE_CHOICES = [
        ('immediate', 'Immediate Alert'),
        ('daily', 'Daily Digest'),
        ('weekly', 'Weekly Digest'),
        ('monthly', 'Monthly Digest'),
    ]

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('sent', 'Sent'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    ]

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='notification_queue'
    )

    contact = models.ForeignKey(
        NotificationContact,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='queued_notifications'
    )

    renewal_item = models.ForeignKey(
        'tracker.RenewalItem',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='queued_notifications'
    )

    recipient_email = models.EmailField()

    notification_type = models.CharField(
        max_length=10,
        choices=TYPE_CHOICES
    )

    status = models.CharField(
        max_length=12,
        choices=STATUS_CHOICES,
        default='pending'
    )

    scheduled_at = models.DateTimeField()

    attempts = models.PositiveIntegerField(default=0)

    max_attempts = models.PositiveIntegerField(default=3)

    sent_at = models.DateTimeField(null=True, blank=True)

    error_message = models.TextField(blank=True)

    deduplication_key = models.CharField(
        max_length=255,
        unique=True
    )

    payload = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['scheduled_at']

    def __str__(self):
        return f'{self.notification_type} - {self.recipient_email}'

class NotificationLog(models.Model):

    STATUS_CHOICES = [
        ('sent', 'Sent'),
        ('failed', 'Failed'),
    ]

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='notification_logs'
    )

    contact = models.ForeignKey(
        NotificationContact,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notification_logs'
    )

    queue_entry = models.ForeignKey(
        NotificationQueue,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='delivery_logs'
    )

    recipient_email = models.EmailField()

    notification_type = models.CharField(max_length=20)

    subject = models.CharField(max_length=255)

    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES
    )

    attempt_number = models.PositiveIntegerField(default=1)

    provider_message_id = models.CharField(
        max_length=255,
        blank=True
    )

    error_message = models.TextField(blank=True)

    payload = models.JSONField(default=dict, blank=True)

    sent_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.recipient_email} - {self.status}'

