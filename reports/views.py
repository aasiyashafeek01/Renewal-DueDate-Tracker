
import csv

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.text import slugify

from organizations.models import Organization, OrganizationMembership
from tracker.models import Category

from .services import (
    get_upcoming_renewals,
    get_finance_cost_summary,
    get_hr_expiry_report,
)


def _get_organization_access(request, organization_id):
    user = request.user

    if user.is_application_superuser:
        organization = get_object_or_404(
            Organization,
            pk=organization_id,
            is_active=True,
        )
        role = 'Super User'
    else:
        membership = get_object_or_404(
            OrganizationMembership.objects.select_related('organization'),
            user=user,
            organization_id=organization_id,
            is_active=True,
            organization__is_active=True,
        )
        organization = membership.organization
        role = membership.get_role_display()

    return organization, role


def _get_days(request, default):
    try:
        days = int(request.GET.get('days', default))
    except (TypeError, ValueError):
        return default

    return days if 1 <= days <= 3650 else default


def _get_category_id(request, organization):
    try:
        category_id = int(request.GET.get('category_id', ''))
    except (TypeError, ValueError):
        return None

    if Category.objects.filter(
        pk=category_id,
        organization=organization,
        is_active=True,
    ).exists():
        return category_id

    return None


def _report_context(organization, role, **kwargs):
    return {
        'organization': organization,
        'role': role,
        **kwargs,
    }


def _csv_safe(value):
    if isinstance(value, str) and value.startswith(
        ('=', '+', '-', '@', '\t', '\r')
    ):
        return "'" + value
    return value


def _csv_response(organization, report_name, headers, rows):
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response.write('\ufeff')

    filename = slugify(organization.name) or 'organization'
    response['Content-Disposition'] = (
        f'attachment; filename="{filename}_{report_name}.csv"'
    )

    writer = csv.writer(response)
    writer.writerow(headers)

    for row in rows:
        writer.writerow([_csv_safe(value) for value in row])

    return response


@login_required
def reports_home(request, organization_id):
    organization, role = _get_organization_access(
        request, organization_id
    )

    return render(
        request,
        'reports/reports_home.html',
        _report_context(organization, role),
    )


@login_required
def upcoming_report(request, organization_id):
    organization, role = _get_organization_access(
        request, organization_id
    )

    days = _get_days(request, 30)
    category_id = _get_category_id(request, organization)

    items = get_upcoming_renewals(
        organization,
        days=days,
        category_id=category_id,
    )

    categories = Category.objects.filter(
        organization=organization,
        is_active=True,
    ).order_by('name')

    return render(
        request,
        'reports/upcoming_report.html',
        _report_context(
            organization,
            role,
            items=items,
            days=days,
            categories=categories,
            selected_category_id=str(category_id) if category_id else '',
            show_cost_column=True,
            export_url_name='reports:export_upcoming',
        ),
    )


@login_required
def financial_summary_report(request, organization_id):
    organization, role = _get_organization_access(
        request, organization_id
    )

    summary = get_finance_cost_summary(organization)

    return render(
        request,
        'reports/financial_summary_report.html',
        _report_context(
            organization,
            role,
            items=summary['items'],
            category_totals=summary['category_totals'],
            grand_totals=summary['grand_totals'],
            start_date=summary['start_date'],
            end_date=summary['end_date'],
        ),
    )


@login_required
def export_upcoming(request, organization_id):
    organization, _ = _get_organization_access(
        request, organization_id
    )

    days = _get_days(request, 30)
    category_id = _get_category_id(request, organization)

    items = get_upcoming_renewals(
        organization,
        days=days,
        category_id=category_id,
    )

    rows = (
        (
            item.item_name,
            item.category.name,
            item.reference_number,
            item.due_date,
            item.owner_name,
            item.owner_email,
            item.renewal_cost,
            item.currency,
            item.status,
        )
        for item in items
    )

    return _csv_response(
        organization,
        'upcoming_renewals',
        [
            'Item',
            'Category',
            'Reference Number',
            'Due Date',
            'Owner',
            'Owner Email',
            'Renewal Cost',
            'Currency',
            'Status',
        ],
        rows,
    )

@login_required
def export_hr_expiry(request, organization_id):
    organization, _ = _get_organization_access(
        request, organization_id
    )

    days = _get_days(request, 30)
    category_id = _get_category_id(request, organization)

    items = get_hr_expiry_report(
        organization,
        days=days,
        category_id=category_id,
    )

    rows = (
        (
            item.item_name,
            item.category.name,
            item.reference_number,
            item.issue_date,
            item.due_date,
            item.issuing_authority,
            item.owner_name,
            item.owner_email,
            item.status,
        )
        for item in items
    )

    return _csv_response(
        organization,
        'hr_document_expiry',
        [
            'Document',
            'Category',
            'Reference Number',
            'Issue Date',
            'Due Date',
            'Issuing Authority',
            'Owner',
            'Owner Email',
            'Status',
        ],
        rows,
    )

@login_required
def export_financial_summary(request, organization_id):
    organization, _ = _get_organization_access(
        request, organization_id
    )

    summary = get_finance_cost_summary(organization)

    rows = [
        (
            'Renewal',
            item.item_name,
            item.category.name,
            item.reference_number,
            item.due_date,
            item.owner_name,
            item.owner_email,
            item.currency,
            item.renewal_cost,
        )
        for item in summary['items']
    ]

    rows.extend(
        (
            'Category Total',
            '',
            row['category__name'],
            '',
            '',
            '',
            '',
            row['currency'],
            row['total_cost'],
        )
        for row in summary['category_totals']
    )

    rows.extend(
        (
            'Grand Total',
            '',
            '',
            '',
            '',
            '',
            '',
            currency,
            total,
        )
        for currency, total in summary['grand_totals'].items()
    )

    return _csv_response(
        organization,
        'financial_summary',
        [
            'Row Type',
            'Item',
            'Category',
            'Reference Number',
            'Due Date',
            'Owner',
            'Owner Email',
            'Currency',
            'Amount',
        ],
        rows,
    )

@login_required
def hr_expiry_report(request, organization_id):
    organization, role = _get_organization_access(
        request, organization_id
    )

    days = _get_days(request, 30)
    category_id = _get_category_id(request, organization)

    items = get_hr_expiry_report(
        organization,
        days=days,
        category_id=category_id,
    )

    categories = Category.objects.filter(
        organization=organization,
        is_active=True,
    ).order_by('name')

    return render(
        request,
        'reports/upcoming_report.html',
        _report_context(
            organization,
            role,
            items=items,
            days=days,
            categories=categories,
            selected_category_id=str(category_id) if category_id else '',
            show_cost_column=False,
            report_title='HR Document Expiry Report',
            export_url_name='reports:export_hr_expiry',
        ),
    )