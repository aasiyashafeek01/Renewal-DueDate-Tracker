
from django.urls import path

from . import views

app_name = 'reports'

urlpatterns = [
    path(
        'organizations/<int:organization_id>/',
        views.reports_home,
        name='home',
    ),
    path(
        'organizations/<int:organization_id>/upcoming/',
        views.upcoming_report,
        name='upcoming',
    ),
    path(
        'organizations/<int:organization_id>/financial/',
        views.financial_summary_report,
        name='financial',
    ),
    path(
        'organizations/<int:organization_id>/export/upcoming/',
        views.export_upcoming,
        name='export_upcoming',
    ),
    path(
        'organizations/<int:organization_id>/export/financial/',
        views.export_financial_summary,
        name='export_financial',
    ),
    path(
        'organizations/<int:organization_id>/hr-expiry/',
        views.hr_expiry_report,
        name='hr_expiry',
    ),
    path(
        'organizations/<int:organization_id>/export/hr-expiry/',
        views.export_hr_expiry,
        name='export_hr_expiry',
    ),
]
