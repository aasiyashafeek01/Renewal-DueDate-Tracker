import hashlib
from datetime import time

from django.core.exceptions import ValidationError
from django.db import models, transaction


def build_contact_scope_string(organization_id, level, category_id, renewal_item_id, email):
    """Build the canonical normalized scope string for a NotificationContact."""
    normalized_email = (email or '').strip().lower()
    if level == 'organization':
        return f'org:{organization_id}:email:{normalized_email}'
    if level == 'category':
        return f'org:{organization_id}:cat:{category_id}:email:{normalized_email}'
    if level == 'item':
        return f'org:{organization_id}:item:{renewal_item_id}:email:{normalized_email}'
    return (
        f'org:{organization_id}:level:{level}:'
        f'{category_id or 0}:{renewal_item_id or 0}:{normalized_email}'
    )


def build_contact_scope_key(organization_id, level, category_id, renewal_item_id, email):
    """
    Return a deterministic 64-char SHA-256 hex digest of the normalized contact scope.

    Using a fixed 64-char digest enforces uniqueness across nullable FK levels in MySQL
    while keeping the unique CharField within MySQL's 255-char index limit (avoiding mysql.W003).
    """
    raw_scope = build_contact_scope_string(
        organization_id,
        level,
        category_id,
        renewal_item_id,
        email,
    )
    return hashlib.sha256(raw_scope.encode('utf-8')).hexdigest()


class NotificationContactQuerySet(models.QuerySet):
    """
    Custom QuerySet that blocks bulk QuerySet.update() on scope-defining fields.

    QuerySet.update() bypasses NotificationContact.save(), which would skip email
    normalization, duplicate validation, and scope_key recalculation. Never use
    QuerySet.update() to modify organization, level, category, renewal_item, or email;
    update instances via save() instead.
    """

    SCOPE_DEFINING_FIELDS = frozenset({
        'organization',
        'organization_id',
        'level',
        'category',
        'category_id',
        'renewal_item',
        'renewal_item_id',
        'email',
        'scope_key',
    })

    def update(self, **kwargs):
        forbidden = self.SCOPE_DEFINING_FIELDS.intersection(kwargs.keys())
        if forbidden:
            fields_list = ', '.join(sorted(forbidden))
            raise ValidationError(
                f'QuerySet.update() must not be used for scope-defining fields ({fields_list}) '
                f'because it bypasses scope_key generation and email normalization. Use save() instead.'
            )
        return super().update(**kwargs)


class NotificationContact(models.Model):

    CONTACT_LEVELS = [
        ('organization', 'Organization'),
        ('category', 'Category'),
        ('item', 'Item'),
    ]

    SCOPE_DEFINING_FIELDS = frozenset({
        'organization',
        'organization_id',
        'level',
        'category',
        'category_id',
        'renewal_item',
        'renewal_item_id',
        'email',
    })

    objects = NotificationContactQuerySet.as_manager()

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

    scope_key = models.CharField(
        max_length=64,
        unique=True,
        editable=False,
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=['organization', 'level', 'is_active'],
                name='idx_ncontact_org_lvl_act',
            ),
        ]

    def __str__(self):
        return f'{self.name} - {self.email}' if self.name else self.email

    def _normalize_fields(self):
        if self.name is not None:
            self.name = self.name.strip()
        if self.email is not None:
            self.email = self.email.strip().lower()

    def build_scope_key(self):
        return build_contact_scope_key(
            self.organization_id,
            self.level,
            self.category_id,
            self.renewal_item_id,
            self.email,
        )

    def clean(self):
        super().clean()
        self._normalize_fields()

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

        if self.organization_id and self.email:
            candidate_key = self.build_scope_key()
            duplicate_exists = (
                NotificationContact.objects.exclude(pk=self.pk)
                .filter(scope_key=candidate_key)
                .exists()
            )
            if duplicate_exists:
                raise ValidationError({
                    'email': 'A notification contact with this email already exists for this scope.'
                })

    def save(self, *args, **kwargs):
        """
        Save the contact after normalizing fields and recalculating scope_key.

        Note: Item-level NotificationContact is a synchronized downstream record of
        RenewalItem (owner_name/owner_email) and never overwrites RenewalItem.
        QuerySet.update() must not be used on scope-defining fields.
        """
        update_fields = kwargs.get('update_fields')
        self._normalize_fields()

        if update_fields is not None:
            fields_set = set(update_fields)
            scope_changed = bool(self.SCOPE_DEFINING_FIELDS.intersection(fields_set))
            if scope_changed:
                self.clean()
                self.scope_key = self.build_scope_key()
                fields_set.add('scope_key')
                if 'email' in fields_set:
                    # Ensure normalized email is persisted alongside scope_key
                    fields_set.add('email')
                kwargs['update_fields'] = list(fields_set)
        else:
            self.clean()
            self.scope_key = self.build_scope_key()

        is_new = self._state.adding
        with transaction.atomic():
            super().save(*args, **kwargs)
            if is_new:
                NotificationPreference.objects.get_or_create(contact=self)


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
    last_sent_at = models.DateTimeField(null=True, blank=True)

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

    immediate_alerts_initialized = models.BooleanField(default=False)

    digest_time = models.TimeField(default=time(8, 0))

    look_ahead_days = models.PositiveIntegerField(default=30)

    is_enabled = models.BooleanField(default=True)
    last_digest_at = models.DateTimeField(null=True, blank=True)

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
        max_length=20,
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
        indexes = [
            models.Index(
                fields=['status', 'scheduled_at'],
                name='idx_notifq_status_sched',
            ),
            models.Index(
                fields=['organization', 'status'],
                name='idx_notifq_org_status',
            ),
        ]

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
        indexes = [
            models.Index(
                fields=['organization', '-created_at'],
                name='idx_notiflog_org_created',
            ),
        ]

    def __str__(self):
        return f'{self.recipient_email} - {self.status}'


class NotificationAlertState(models.Model):
    """
    Tracks whether an item is currently inside a contact's alert scope.
    Prevents repeated immediate alerts for the same scope entry.
    """

    contact = models.ForeignKey(
        NotificationContact,
        on_delete=models.CASCADE,
        related_name='alert_states',
    )

    renewal_item = models.ForeignKey(
        'tracker.RenewalItem',
        on_delete=models.CASCADE,
        related_name='notification_alert_states',
    )

    scope_signature = models.CharField(max_length=64)

    is_in_scope = models.BooleanField(default=True)

    entered_scope_at = models.DateTimeField()

    last_checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['contact', 'renewal_item'],
                name='uniq_notif_alert_contact_item',
            ),
        ]
        indexes = [
            models.Index(
                fields=['renewal_item', 'is_in_scope'],
                name='idx_alertstate_item_scope',
            ),
        ]

    def __str__(self):
        return f'{self.contact.email} - {self.renewal_item}'
