
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User


@admin.register(User)
class CustomUserAdmin(UserAdmin):

    fieldsets = UserAdmin.fieldsets + (
        ('Additional Information', {
            'fields': ('user_id', 'mobile_number', 'whatsapp_number', 'must_change_password'),
        }),
    )

    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Additional Information', {
            'fields': ('email', 'user_id', 'mobile_number', 'whatsapp_number', 'must_change_password'),
        }),
    )

    list_display = (
        'username',
        'email',
        'user_id',
        'mobile_number',
        'whatsapp_number',
        'must_change_password',
        'is_staff',
        'is_active',
    )

    search_fields = (
        'username',
        'email',
        'user_id',
        'mobile_number',
        'whatsapp_number',
    )
