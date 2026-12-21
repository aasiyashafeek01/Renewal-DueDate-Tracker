from django.urls import path

from . import views

app_name = 'owners'

urlpatterns = [
    path(
        'organizations/<int:organization_id>/',
        views.owner_list,
        name='owner_list',
    ),
    path(
        'organizations/<int:organization_id>/create/',
        views.owner_create,
        name='owner_create',
    ),
    path(
        'organizations/<int:organization_id>/<int:owner_id>/edit/',
        views.owner_edit,
        name='owner_edit',
    ),
    path(
        'organizations/<int:organization_id>/<int:owner_id>/toggle-status/',
        views.owner_toggle_status,
        name='owner_toggle_status',
    ),
    path(
        'organizations/<int:organization_id>/company-owners/',
        views.organization_owners,
        name='organization_owners',
    ),
    path(
        'organizations/<int:organization_id>/types/',
        views.owner_type_list,
        name='owner_type_list',
    ),
    path(
        'organizations/<int:organization_id>/types/create/',
        views.owner_type_create,
        name='owner_type_create',
    ),
    path(
        'organizations/<int:organization_id>/types/<int:type_id>/edit/',
        views.owner_type_edit,
        name='owner_type_edit',
    ),
    path(
        'organizations/<int:organization_id>/types/<int:type_id>/toggle-status/',
        views.owner_type_toggle_status,
        name='owner_type_toggle_status',
    ),
    path(
        'organizations/<int:organization_id>/types/<int:type_id>/delete/',
        views.owner_type_delete,
        name='owner_type_delete',
    ),
]
