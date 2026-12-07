from django.urls import path

from . import views

app_name = 'organizations'

urlpatterns = [
    path('', views.organization_list, name='organization_list'),
    path('create/', views.organization_create, name='organization_create'),
    path(
        '<int:pk>/edit/',
        views.organization_update,
        name='organization_update',
    ),
    path(
        '<int:pk>/toggle-status/',
        views.organization_toggle_status,
        name='organization_toggle_status',
    ),
]
