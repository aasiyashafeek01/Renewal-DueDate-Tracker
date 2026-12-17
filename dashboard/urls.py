from django.urls import path

from . import views

app_name = 'dashboard'

urlpatterns = [
    path('', views.dashboard_home, name='home'),
    path(
        'organizations/<int:organization_id>/',
        views.organization_dashboard,
        name='organization',
    ),
]