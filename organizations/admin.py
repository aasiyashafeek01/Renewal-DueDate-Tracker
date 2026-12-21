
from django.contrib import admin
from .models import MembershipCategoryPermission, Organization, OrganizationMembership


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'timezone_name', 'is_active', 'created_at')
    search_fields = ('name', 'code')
    list_filter = ('is_active',)


@admin.register(OrganizationMembership)
class OrganizationMembershipAdmin(admin.ModelAdmin):
    list_display = ('user', 'organization', 'role', 'has_all_categories', 'is_active', 'joined_at')
    search_fields = ('user__username', 'organization__name')
    list_filter = ('role', 'has_all_categories', 'is_active')


@admin.register(MembershipCategoryPermission)
class MembershipCategoryPermissionAdmin(admin.ModelAdmin):
    list_display = ('membership', 'category', 'granted_by', 'granted_at')
    search_fields = ('membership__user__email', 'category__name')
