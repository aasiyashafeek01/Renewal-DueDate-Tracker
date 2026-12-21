from django.contrib import admin

from .models import CategoryOwner, OrganizationOwner, Owner, OwnerType


@admin.register(OwnerType)
class OwnerTypeAdmin(admin.ModelAdmin):
    list_display = ['name', 'organization', 'is_active']
    list_filter = ['organization', 'is_active']
    search_fields = ['name']


@admin.register(Owner)
class OwnerAdmin(admin.ModelAdmin):
    list_display = [
        'owner_ref',
        'name',
        'organization',
        'owner_type',
        'is_category_level_owner',
        'email_alert_type',
        'primary_email',
        'is_active',
    ]
    list_filter = ['organization', 'owner_type', 'is_category_level_owner', 'email_alert_type', 'is_active']
    search_fields = ['owner_ref', 'name', 'primary_email', 'secondary_email']


@admin.register(OrganizationOwner)
class OrganizationOwnerAdmin(admin.ModelAdmin):
    list_display = ['organization', 'owner', 'created_at']
    list_filter = ['organization']


@admin.register(CategoryOwner)
class CategoryOwnerAdmin(admin.ModelAdmin):
    list_display = ['category', 'owner', 'created_at']
    list_filter = ['category__organization']
