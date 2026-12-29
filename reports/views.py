
import csv
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.text import slugify

from organizations.models import Organization, OrganizationMembership
from organizations.permissions import (
    can_access_category,
    get_permitted_categories,
)
from owners.models import Owner
from tracker.models import Category

from .services import (
    get_report_date_range,
    get_report_items,
    get_finance_cost_summary,
    get_hr_expiry_report,
)


def _get_organization_access(request, organization_id):
    user = request.user

    if user.is_application_superuser:
        organization = get_object_or_404(
            Organization, pk=organization_id, is_active=True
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

    category = Category.objects.filter(
        pk=category_id,
        organization=organization,
        is_active=True,
    ).first()
    if category is not None:
        if not can_access_category(request.user, organization, category):
            raise PermissionDenied
        return category_id
    return None


def _get_owner_id(request, organization, permitted_categories):
    owner_id = request.GET.get('owner_id', '')
    if not owner_id:
        return None

    if Owner.objects.filter(
        pk=owner_id,
        organization=organization,
        is_active=True,
        renewal_items__organization=organization,
        renewal_items__status='active',
        renewal_items__category__in=permitted_categories,
    ).exists():
        return owner_id
    return None


def _get_date(value):
    return parse_date(value) if value else None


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


def _due_report_filters(request, organization):
    allowed_periods = {'next_7_days', 'this_month', 'this_year','next_month', 'custom'}
    period = request.GET.get('period', 'this_month')
    if period not in allowed_periods:
        period = 'next_7_days'

    days = _get_days(request, 7)
    start_date = end_date = None

    if period == 'custom':
        start_date = timezone.localdate()
        end_date = start_date + timedelta(days=days)

    start_date, end_date = get_report_date_range(
        period,
        days=days,
        start_date=start_date,
        end_date=end_date,
    )

    permitted_categories = get_permitted_categories(
        request.user,
        organization,
        include_inactive=False,
    )
    category_id = _get_category_id(request, organization)
    owner_id = _get_owner_id(request, organization, permitted_categories)
    search = request.GET.get('search', '').strip()[:100]
    sort_order = request.GET.get('sort_order', 'asc')
    if sort_order not in {'asc', 'desc'}:
        sort_order = 'asc'

    items = get_report_items(
        organization,
        start_date=start_date,
        end_date=end_date,
        category_id=category_id,
        search=search,
        owner_id=owner_id,
        sort_by='due_date',
        sort_order=sort_order,
        permitted_categories=permitted_categories,
        user=request.user,
    )

    return {
        'items': items,
        'period': period,
        'days': days,
        'start_date': start_date,
        'end_date': end_date,
        'category_id': category_id,
        'owner_id': owner_id,
        'search': search,
        'sort_order': sort_order,
        'permitted_categories': permitted_categories,
    }


def _cost_report_filters(request, organization):
    allowed_periods = {'next_7_days', 'this_month', 'next_month','this_year', 'custom'}
    period = request.GET.get('period', 'this_month')
    if period not in allowed_periods:
        period = 'next_month'

    start_date = _get_date(request.GET.get('start_date'))
    end_date = _get_date(request.GET.get('end_date'))

    if period == 'custom':
        today = timezone.localdate()
        start_date = start_date or today
        end_date = end_date or (today + timedelta(days=30))

        if start_date > end_date:
            start_date = today
            end_date = today + timedelta(days=30)

    start_date, end_date = get_report_date_range(
        period,
        start_date=start_date,
        end_date=end_date,
    )

    category_id = _get_category_id(request, organization)
    search = request.GET.get('search', '').strip()[:100]

    sort_by = request.GET.get('sort_by', 'due_date')
    if sort_by not in {'due_date', 'renewal_cost'}:
        sort_by = 'due_date'

    sort_order = request.GET.get('sort_order', 'asc')
    if sort_order not in {'asc', 'desc'}:
        sort_order = 'asc'

    return {
        'period': period,
        'start_date': start_date,
        'end_date': end_date,
        'category_id': category_id,
        'search': search,
        'sort_by': sort_by,
        'sort_order': sort_order,
    }


@login_required
def reports_home(request, organization_id):
    organization, role = _get_organization_access(request, organization_id)
    return render(
        request,
        'reports/reports_home.html',
        _report_context(organization, role),
    )


@login_required
def upcoming_report(request, organization_id):
    organization, role = _get_organization_access(request, organization_id)
    filters = _due_report_filters(request, organization)

    today = timezone.localdate()
    for item in filters['items']:
        item.days_remaining = (item.due_date - today).days

    categories = filters['permitted_categories']

    owners = Owner.objects.filter(
        organization=organization,
        is_active=True,
        renewal_items__organization=organization,
        renewal_items__status='active',
        renewal_items__category__in=categories,
    ).distinct().order_by('name')

    return render(
        request,
        'reports/upcoming_report.html',
        _report_context(
            organization,
            role,
            **filters,
            categories=categories,
            owners=owners,
            selected_category_id=str(filters['category_id'] or ''),
            selected_owner_id=str(filters['owner_id'] or ''),
            show_cost_column=True,
            export_url_name='reports:export_upcoming',
            show_days_remaining=True,
            export_query=request.GET.urlencode(),
        ),
    )


@login_required
def financial_summary_report(request, organization_id):
    organization, role = _get_organization_access(request, organization_id)
    filters = _cost_report_filters(request, organization)
    categories = get_permitted_categories(
        request.user,
        organization,
        include_inactive=False,
    )

    summary = get_finance_cost_summary(
        organization,
        start_date=filters['start_date'],
        end_date=filters['end_date'],
        category_id=filters['category_id'],
        search=filters['search'],
        sort_by=filters['sort_by'],
        sort_order=filters['sort_order'],
        permitted_categories=categories,
        user=request.user,
    )

    context = {
        **filters,
        **summary,
        'categories': categories,
        'selected_category_id': str(filters['category_id'] or ''),
        'export_query': request.GET.urlencode(),
    }

    return render(
        request,
        'reports/financial_summary_report.html',
        _report_context(organization, role, **context),
    )


@login_required
def export_upcoming(request, organization_id):
    organization, _ = _get_organization_access(request, organization_id)
    filters = _due_report_filters(request, organization)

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
        for item in filters['items']
    )

    return _csv_response(
        organization,
        'upcoming_renewals',
        [
            'Item', 'Category', 'Reference Number', 'Due Date',
            'Owner', 'Owner Email', 'Renewal Cost', 'Currency', 'Status',
        ],
        rows,
    )


@login_required
def export_financial_summary(request, organization_id):
    organization, _ = _get_organization_access(request, organization_id)
    filters = _cost_report_filters(request, organization)
    permitted_categories = get_permitted_categories(
        request.user,
        organization,
        include_inactive=False,
    )

    summary = get_finance_cost_summary(
        organization,
        start_date=filters['start_date'],
        end_date=filters['end_date'],
        category_id=filters['category_id'],
        search=filters['search'],
        sort_by=filters['sort_by'],
        sort_order=filters['sort_order'],
        permitted_categories=permitted_categories,
        user=request.user,
    )

    rows = [
        (
            'Renewal', item.item_name, item.category.name,
            item.reference_number, item.due_date, item.owner_name,
            item.owner_email, item.currency, item.renewal_cost,
        )
        for item in summary['items']
    ]

    rows.extend(
        (
            'Category Total', '', row['category__name'], '', '', '', '',
            row['currency'], row['total_cost'],
        )
        for row in summary['category_totals']
    )

    rows.extend(
        ('Grand Total', '', '', '', '', '', '', currency, total)
        for currency, total in summary['grand_totals'].items()
    )

    return _csv_response(
        organization,
        'renewal_cost_report',
        [
            'Row Type', 'Item', 'Category', 'Reference Number', 'Due Date',
            'Owner', 'Owner Email', 'Currency', 'Amount',
        ],
        rows,
    )


@login_required
def hr_expiry_report(request, organization_id):
    organization, role = _get_organization_access(request, organization_id)

    days = _get_days(request, 30)
    category_id = _get_category_id(request, organization)
    categories = get_permitted_categories(
        request.user,
        organization,
        include_inactive=False,
    )

    items = get_hr_expiry_report(
        organization,
        days=days,
        category_id=category_id,
        permitted_categories=categories,
        user=request.user,
    )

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
            show_days_remaining=False,
        ),
    )


@login_required
def export_hr_expiry(request, organization_id):
    organization, _ = _get_organization_access(request, organization_id)

    days = _get_days(request, 30)
    category_id = _get_category_id(request, organization)
    permitted_categories = get_permitted_categories(
        request.user,
        organization,
        include_inactive=False,
    )

    items = get_hr_expiry_report(
        organization,
        days=days,
        category_id=category_id,
        permitted_categories=permitted_categories,
        user=request.user,
    )

    rows = (
        (
            item.item_name, item.category.name, item.reference_number,
            item.issue_date, item.due_date, item.issuing_authority,
            item.owner_name, item.owner_email, item.status,
        )
        for item in items
    )

    return _csv_response(
        organization,
        'hr_document_expiry',
        [
            'Document', 'Category', 'Reference Number', 'Issue Date',
            'Due Date', 'Issuing Authority', 'Owner', 'Owner Email', 'Status',
        ],
        rows,
    )
