from django.urls import path

from . import views

app_name = 'notifications'

urlpatterns = [
    path(
        'organizations/<int:organization_id>/',
        views.notification_settings,
        name='notification_settings',
    ),
    path(
        'organizations/<int:organization_id>/schedule/',
        views.schedule_edit,
        name='schedule_edit',
    ),
    path(
        'organizations/<int:organization_id>/contacts/org/create/',
        views.org_contact_create,
        name='org_contact_create',
    ),
    path(
        'organizations/<int:organization_id>/contacts/category/create/',
        views.category_contact_create,
        name='category_contact_create',
    ),
    path(
        'organizations/<int:organization_id>/contacts/<int:pk>/edit/',
        views.contact_edit,
        name='contact_edit',
    ),
    path(
        'organizations/<int:organization_id>/contacts/<int:pk>/toggle-status/',
        views.contact_toggle_status,
        name='contact_toggle_status',
    ),
    path(
        'organizations/<int:organization_id>/contacts/<int:pk>/delete/',
        views.contact_delete,
        name='contact_delete',
    ),
    path(
        'organizations/<int:organization_id>/logs/',
        views.notification_logs,
        name='notification_logs',
    ),
    path(
        'organizations/<int:organization_id>/queue/',
        views.notification_queue,
        name='notification_queue',
    ),
]
