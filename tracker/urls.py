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
]