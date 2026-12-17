
from django.urls import path

from . import views

app_name = 'tracker'

urlpatterns = [
    path(
        'organizations/<int:organization_id>/categories/',
        views.category_list,
        name='category_list',
    ),
    path(
        'organizations/<int:organization_id>/categories/create/',
        views.category_create,
        name='category_create',
    ),
    path(
        'organizations/<int:organization_id>/categories/<int:pk>/edit/',
        views.category_edit,
        name='category_edit',
    ),
    path(
        'organizations/<int:organization_id>/categories/<int:pk>/toggle-status/',
        views.category_toggle_status,
        name='category_toggle_status',
    ),

    path(
        'organizations/<int:organization_id>/items/',
        views.item_list,
        name='item_list',
    ),
    path(
        'organizations/<int:organization_id>/items/create/',
        views.item_create,
        name='item_create',
    ),
    path(
        'organizations/<int:organization_id>/items/<uuid:pk>/',
        views.item_detail,
        name='item_detail',
    ),
    path(
        'organizations/<int:organization_id>/items/<uuid:pk>/edit/',
        views.item_edit,
        name='item_edit',
    ),
    path(
        'organizations/<int:organization_id>/items/<uuid:pk>/delete/',
        views.item_delete,
        name='item_delete',
    ),
    path(
        'organizations/<int:organization_id>/items/<uuid:pk>/renew/',
        views.item_renew,
        name='item_renew',
    ),
    path(
        'organizations/<int:organization_id>/items/<uuid:pk>/cancel/',
        views.item_cancel,
        name='item_cancel',
    ),
    path(
        'organizations/<int:organization_id>/items/import/',
        views.item_import,
        name='item_import',
    ),
    path(
        'audit-logs/',
        views.audit_log_list,
        name='audit_log_all',
    ),
    path(
        'organizations/<int:organization_id>/audit-logs/',
        views.audit_log_list,
        name='audit_log_list',
    ),
]
