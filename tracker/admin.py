
from django.contrib import admin
from .models import Category, RenewalItem, RenewalHistory, AuditLog


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'organization',
        'default_alert_days',
        'is_active',
        'created_at',
    )
    search_fields = ('name', 'organization__name')
    list_filter = ('is_active', 'organization')


@admin.register(RenewalItem)
class RenewalItemAdmin(admin.ModelAdmin):
    list_display = (
        'item_name',
        'organization',
        'category',
        'due_date',
        'owner',
        'owner_name',
        'status',
    )
    search_fields = (
        'item_name',
        'reference_number',
        'owner_name',
        'owner_email',
    )
    list_filter = ('status', 'category', 'organization')
    readonly_fields = ('id', 'created_at', 'updated_at')


@admin.register(RenewalHistory)
class RenewalHistoryAdmin(admin.ModelAdmin):
    list_display = (
        'item_name',
        'action',
        'category_name',
        'previous_due_date',
        'previous_status',
        'renewed_by',
        'renewed_at',
    )
    search_fields = ('item_name', 'category_name', 'reference_number', 'owner_email')
    list_filter = ('action', 'previous_status', 'renewed_at')


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = (
        'organization',
        'user',
        'action',
        'model_name',
        'record_id',
        'created_at',
    )
    search_fields = ('model_name', 'record_id', 'description')
    list_filter = ('action', 'model_name', 'organization')
    readonly_fields = (
        'organization',
        'user',
        'action',
        'model_name',
        'record_id',
        'old_values',
        'new_values',
        'description',
        'created_at',
    )
