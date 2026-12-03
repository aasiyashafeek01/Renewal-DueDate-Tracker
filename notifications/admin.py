
from django.contrib import admin
from .models import (
    NotificationContact,
    NotificationPreference,
    NotificationSchedule,
    NotificationQueue,
    NotificationLog,
)


@admin.register(NotificationContact)
class NotificationContactAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'email',
        'organization',
        'level',
        'is_active',
    )

    search_fields = ('name', 'email', 'organization__name')

    list_filter = ('level', 'is_active', 'organization')


@admin.register(NotificationPreference)
class NotificationPreferenceAdmin(admin.ModelAdmin):
    list_display = (
        'contact',
        'frequency',
        'grouping',
        'is_enabled',
    )

    list_filter = ('frequency', 'grouping', 'is_enabled')


@admin.register(NotificationSchedule)
class NotificationScheduleAdmin(admin.ModelAdmin):
    list_display = (
        'organization',
        'digest_day',
        'digest_time',
        'look_ahead_days',
        'is_enabled',
    )

    list_filter = ('digest_day', 'is_enabled')


@admin.register(NotificationQueue)
class NotificationQueueAdmin(admin.ModelAdmin):
    list_display = (
        'organization',
        'recipient_email',
        'notification_type',
        'status',
        'scheduled_at',
        'attempts',
    )

    search_fields = ('recipient_email', 'deduplication_key')

    list_filter = ('notification_type', 'status', 'organization')

    readonly_fields = ('created_at', 'sent_at')


@admin.register(NotificationLog)
class NotificationLogAdmin(admin.ModelAdmin):
    list_display = (
        'organization',
        'recipient_email',
        'notification_type',
        'status',
        'attempt_number',
        'sent_at',
    )

    search_fields = ('recipient_email', 'subject')

    list_filter = ('status', 'notification_type', 'organization')

    readonly_fields = ('created_at',)
