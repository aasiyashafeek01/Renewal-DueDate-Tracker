import csv
import json
from decimal import Decimal
from datetime import date, datetime, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_date
from django.utils.text import slugify
from django.views.decorators.http import require_POST
from django.utils import timezone
from django.contrib.auth import get_user_model

from organizations.models import Organization, OrganizationMembership, MembershipCategoryPermission
from organizations.permissions import (
    can_access_category,
    can_edit_items,
    can_manage_owners,
    get_accessible_organizations,
    get_permitted_categories,
    get_user_role_display,
    is_company_admin,
)
from owners.models import Owner

from .forms import CategoryForm, RenewalItemForm, ExcelImportForm, CategoryAccessForm
from .models import AuditLog, Category, RenewalHistory, RenewalItem
from .import_services import validate_excel_file, import_renewal_items

User = get_user_model()

can_manage_categories = is_company_admin
can_manage_items = is_company_admin
get_user_role = get_user_role_display


def _check_posted_category_access(request, organization):
    raw_category_id = (request.POST.get('category') or '').strip()
    if raw_category_id.isdigit():
        posted_category = Category.objects.filter(
            pk=int(raw_category_id)
        ).first()
        if posted_category is not None and not can_access_category(
            request.user, organization, posted_category
        ):
            raise PermissionDenied

# ---------------- CATEGORY MANAGEMENT ----------------

@login_required
def category_list(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )
    if request.user.is_application_superuser:
        role = 'Super User'
    else:
        membership = get_object_or_404(
            OrganizationMembership,
            user=request.user,
            organization=organization,
            is_active=True,
        )
        role = membership.get_role_display()

    categories = get_permitted_categories(
        request.user,
        organization,
        include_inactive=True,
    )

    return render(request, 'tracker/category_list.html', {
        'organization': organization,
        'role': role,
        'categories': categories,
        'can_manage': can_manage_categories(request.user, organization),
        'can_manage_owner_assignments': can_manage_owners(
            request.user, organization
        ),
    })


@login_required
def category_create(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )
    if request.user.is_application_superuser:
        role = 'Super User'
    else:
        membership = get_object_or_404(
            OrganizationMembership,
            user=request.user,
            organization=organization,
            is_active=True,
        )
        role = membership.get_role_display()
    if not can_manage_categories(request.user, organization):
        raise PermissionDenied

    form = CategoryForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        category = form.save(commit=False)
        category.organization = organization
        category.save()

        messages.success(request, 'Category created successfully.')
        return redirect('tracker:category_list', organization_id=organization.id)

    return render(request, 'tracker/category_form.html', {
        'form': form,
        'role': role,
        'organization': organization,
        'title': 'Add Category',
    })


@login_required
def category_edit(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_manage_categories(request.user, organization):
        raise PermissionDenied

    category = get_object_or_404(
        Category,
        pk=pk,
        organization=organization,
    )

    if request.user.is_application_superuser:
        role = 'Super User'
    else:
        membership = get_object_or_404(
            OrganizationMembership,
            user=request.user,
            organization=organization,
            is_active=True,
        )
        role = membership.get_role_display()

    form = CategoryForm(request.POST or None, instance=category)

    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Category updated successfully.')
        return redirect('tracker:category_list', organization_id=organization.id)

    return render(request, 'tracker/category_form.html', {
        'form': form,
        'role': role,
        'organization': organization,
        'title': 'Edit Category',
    })


@login_required
@require_POST
def category_toggle_status(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_manage_categories(request.user, organization):
        raise PermissionDenied

    category = get_object_or_404(
        Category,
        pk=pk,
        organization=organization,
    )

    category.is_active = not category.is_active
    category.save(update_fields=['is_active'])

    messages.success(request, 'Category status updated.')
    return redirect('tracker:category_list', organization_id=organization.id)



@login_required
def item_list(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if request.user.is_application_superuser:
        role = 'Super User'
    else:
        membership = get_object_or_404(
            OrganizationMembership,
            user=request.user,
            organization=organization,
            is_active=True,
        )
        role = membership.get_role_display()

    permitted_categories = get_permitted_categories(
        request.user,
        organization,
        include_inactive=True,
    )

    items = RenewalItem.objects.filter(
        organization=organization,
        category__in=permitted_categories,
        next_versions__isnull=True,
    ).select_related('category', 'created_by').distinct()

    search = request.GET.get('q', '').strip()
    category_id = request.GET.get('category', '').strip()
    status = request.GET.get('status', '').strip()
    due_period = request.GET.get('due_period', '').strip()
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()

    today = date.today()
    week_end = today + timedelta(days=6)
    month_start = today.replace(day=1)

    if search:
        search_date = parse_date(search)

        search_filter = (
            Q(item_name__icontains=search)
            | Q(reference_number__icontains=search)
            | Q(owner_name__icontains=search)
            | Q(issuing_authority__icontains=search)
        )

        if search_date:
            search_filter |= Q(due_date=search_date)

        # Search Owner Reference through the related Owner.
        search_filter |= Q(owner__owner_ref__icontains=search)

        items = items.filter(search_filter)

    if category_id.isdigit():
        selected_cat = get_object_or_404(
            Category,
            pk=int(category_id),
            organization=organization,
        )
        if not can_access_category(request.user, organization, selected_cat):
            raise PermissionDenied
        items = items.filter(category_id=selected_cat.id)

    valid_statuses = dict(RenewalItem.STATUS_CHOICES)
    if status in valid_statuses:
        items = items.filter(status=status)

    if due_period == 'today':
        items = items.filter(due_date=today)

    elif due_period == 'this_week':
        items = items.filter(
            due_date__range=(today, week_end)
        )

    elif due_period == 'this_month':
        next_month = (
            month_start.replace(day=28) + timedelta(days=4)
        ).replace(day=1)

        items = items.filter(
            due_date__gte=month_start,
            due_date__lt=next_month,
        )

    elif due_period == 'next_month':
        next_month = (
            month_start.replace(day=28) + timedelta(days=4)
        ).replace(day=1)
        following_month = (
            next_month.replace(day=28) + timedelta(days=4)
        ).replace(day=1)

        items = items.filter(
            due_date__gte=next_month,
            due_date__lt=following_month,
        )

    elif due_period == 'overdue':
        items = items.filter(
            due_date__lt=today,
        ).exclude(status='cancelled')

    elif due_period == 'custom':
        parsed_from = parse_date(date_from) if date_from else None
        parsed_to = parse_date(date_to) if date_to else None

        if parsed_from and parsed_to and parsed_from <= parsed_to:
            items = items.filter(
                due_date__range=(parsed_from, parsed_to)
            )
        elif parsed_from:
            items = items.filter(due_date__gte=parsed_from)
        elif parsed_to:
            items = items.filter(due_date__lte=parsed_to)

    return render(request, 'tracker/item_list.html', {
        'organization': organization,
        'items': items,
        'role': role,
        'categories': permitted_categories,
        'search': search,
        'selected_category': category_id,
        'selected_status': status,
        'selected_due_period': due_period,
        'date_from': date_from,
        'date_to': date_to,
        'can_manage': can_manage_items(request.user, organization),
        'can_edit': can_edit_items(request.user, organization),
        'status_choices': RenewalItem.STATUS_CHOICES,
    })



@login_required
def item_detail(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    item = get_object_or_404(
        RenewalItem.objects.select_related(
            'category',
            'created_by',
            'previous_version',
            'owner',
        ).prefetch_related(
            'documents',
            'history_entries__renewed_to',
            'next_versions',
        ),
        pk=pk,
        organization=organization,
    )

    if not can_access_category(request.user, organization, item.category):
        raise PermissionDenied

    role = get_user_role(request.user, organization)

    # Activity records for this item only.
    activities = AuditLog.objects.filter(
        organization=organization,
        model_name='RenewalItem',
        record_id=str(item.pk),
    ).select_related('user')

    # Activity type filter.
    activity_type = request.GET.get('activity_type', '').strip()

    activity_action_choices = [
        ('create', 'Created'),
        ('update', 'Modified'),
        ('renew', 'Renewed'),
        ('cancel', 'Cancelled'),
        ('delete', 'Deleted'),
    ]

    valid_actions = dict(activity_action_choices)

    if activity_type in valid_actions:
        activities = activities.filter(action=activity_type)
    else:
        activity_type = ''

    # Date period filter.
    date_period = request.GET.get('date_period', '').strip()
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()

    today = timezone.localdate()

    if date_period == 'today':
        activities = activities.filter(
            created_at__date=today
        )

    elif date_period == 'this_week':
        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)

        activities = activities.filter(
            created_at__date__gte=week_start,
            created_at__date__lte=week_end,
        )

    elif date_period == 'this_month':
        activities = activities.filter(
            created_at__year=today.year,
            created_at__month=today.month,
        )

    elif date_period == 'custom':
        parsed_from = parse_date(date_from) if date_from else None
        parsed_to = parse_date(date_to) if date_to else None

        if parsed_from:
            activities = activities.filter(
                created_at__date__gte=parsed_from
            )

        if parsed_to:
            activities = activities.filter(
                created_at__date__lte=parsed_to
            )

    else:
        date_period = ''

    # Sorting.
    sort_by = request.GET.get('sort_by', 'latest').strip()

    if sort_by == 'earliest':
        activities = activities.order_by('created_at')
    else:
        sort_by = 'latest'
        activities = activities.order_by('-created_at')

    # Human-readable labels for stored JSON snapshot fields.
    field_labels = {
        'id': 'ID',
        'item_name': 'Item Name',
        'reference_number': 'Reference Number',
        'category_id': 'Category ID',
        'category_name': 'Category',
        'issue_date': 'Issue Date',
        'due_date': 'Due Date',
        'issuing_authority': 'Issuing Authority',
        'description': 'Description',
        'owner_name': 'Owner Name',
        'owner_ref': 'Owner Reference',
        'owner_email': 'Owner Email',
        'renewal_cost': 'Renewal Cost',
        'currency': 'Currency',
        'status': 'Status',
        'organization_id': 'Organization ID',
        'previous_version_id': 'Previous Version ID',
    }

    def prepare_value_rows(values):
        rows = []

        if not isinstance(values, dict):
            return rows

        for key, value in values.items():
            label = field_labels.get(
                key,
                key.replace('_', ' ').title(),
            )

            if value is None or value == '':
                value = '-'

            rows.append({
                'label': label,
                'value': value,
            })

        return rows

    # Get renewal history for this item.
    renewal_history = item.history_entries.select_related(
        'renewed_to',
        'renewed_by',
    ).all()

    last_renewal = renewal_history.filter(
        action='renew'
    ).order_by('-renewed_at').first()

    # If this is a renewed record, find the renewal event
    # recorded against its previous version.
    if not last_renewal and item.previous_version:
        last_renewal = item.previous_version.history_entries.filter(
            action='renew',
            renewed_to=item,
        ).select_related(
            'renewed_by',
            'renewed_to',
        ).order_by('-renewed_at').first()

    # Attach readable snapshot rows and renewed-item links.
    renewed_item = (
        last_renewal.renewed_to
        if last_renewal
        else None
    )

    for activity in activities:
        activity.old_value_rows = prepare_value_rows(
            activity.old_values
        )

        activity.new_value_rows = prepare_value_rows(
            activity.new_values
        )

        activity.change_rows = []

        if activity.action == 'update':
            old_values = activity.old_values or {}
            new_values = activity.new_values or {}

            if isinstance(old_values, dict) and isinstance(new_values, dict):
                for key in dict.fromkeys(
                        list(old_values.keys()) + list(new_values.keys())
                ):
                    old_value = old_values.get(key)
                    new_value = new_values.get(key)

                    if old_value != new_value:
                        activity.change_rows.append({
                            'label': field_labels.get(
                                key,
                                key.replace('_', ' ').title(),
                            ),
                            'old_value': old_value,
                            'new_value': new_value,
                        })

        activity.renewed_item = (
            renewed_item
            if activity.action == 'renew'
            else None
        )

        activity.renewed_item = (
            renewed_item
            if activity.action == 'renew'
            else None
        )

    next_versions = item.next_versions.all()

    return render(request, 'tracker/item_detail.html', {
        'organization': organization,
        'item': item,
        'role': role,
        'renewal_history': renewal_history,
        'last_renewal': last_renewal,
        'next_versions': next_versions,
        'activities': activities,
        'activity_action_choices': activity_action_choices,
        'selected_activity_type': activity_type,
        'selected_date_period': date_period,
        'activity_date_from': date_from,
        'activity_date_to': date_to,
        'selected_sort_by': sort_by,
        'can_manage': can_manage_items(
            request.user, organization
        ),
        'can_edit': can_edit_items(
            request.user, organization
        ),
    })

@login_required
def item_activity_export_excel(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    item = get_object_or_404(
        RenewalItem,
        pk=pk,
        organization=organization,
    )

    if not can_access_category(request.user, organization, item.category):
        raise PermissionDenied

    activities = AuditLog.objects.filter(
        organization=organization,
        model_name='RenewalItem',
        record_id=str(item.pk),
    ).select_related('user')

    # Apply the same Activity Type filter as the detail page.
    activity_type = request.GET.get('activity_type', '').strip()

    valid_actions = {
        'create', 'update', 'renew', 'cancel', 'delete',
    }

    if activity_type in valid_actions:
        activities = activities.filter(action=activity_type)

    # Apply the same Date Period filter.
    date_period = request.GET.get('date_period', '').strip()
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()

    today = timezone.localdate()

    if date_period == 'today':
        activities = activities.filter(created_at__date=today)

    elif date_period == 'this_week':
        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)

        activities = activities.filter(
            created_at__date__gte=week_start,
            created_at__date__lte=week_end,
        )

    elif date_period == 'this_month':
        activities = activities.filter(
            created_at__year=today.year,
            created_at__month=today.month,
        )

    elif date_period == 'custom':
        parsed_from = parse_date(date_from) if date_from else None
        parsed_to = parse_date(date_to) if date_to else None

        if parsed_from:
            activities = activities.filter(
                created_at__date__gte=parsed_from
            )

        if parsed_to:
            activities = activities.filter(
                created_at__date__lte=parsed_to
            )

    # Apply the same sorting as the detail page.
    sort_by = request.GET.get('sort_by', 'latest').strip()

    if sort_by == 'earliest':
        activities = activities.order_by('created_at')
    else:
        activities = activities.order_by('-created_at')

    action_labels = {
        'create': 'Created',
        'update': 'Modified',
        'renew': 'Renewed',
        'cancel': 'Cancelled',
        'delete': 'Deleted',
    }

    field_labels = {
        'id': 'ID',
        'item_name': 'Item Name',
        'reference_number': 'Reference Number',
        'category_id': 'Category ID',
        'category_name': 'Category',
        'issue_date': 'Issue Date',
        'due_date': 'Due Date',
        'issuing_authority': 'Issuing Authority',
        'description': 'Description',
        'owner_name': 'Owner Name',
        'owner_ref': 'Owner Reference',
        'owner_email': 'Owner Email',
        'renewal_cost': 'Renewal Cost',
        'currency': 'Currency',
        'status': 'Status',
        'organization_id': 'Organization ID',
        'previous_version_id': 'Previous Version ID',
    }

    def format_value(value):
        if value is None or value == '':
            return '-'

        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)

        return str(value)

    def format_snapshot(values):
        if not isinstance(values, dict):
            return '-'

        rows = []

        for key, value in values.items():
            label = field_labels.get(
                key,
                key.replace('_', ' ').title(),
            )
            rows.append(f'{label}: {format_value(value)}')

        return '\n'.join(rows) if rows else '-'

    # Find the new record linked to each renewal event.
    renewal_links = {}

    renewal_records = RenewalHistory.objects.filter(
        organization=organization,
        original_item=item,
        action='renew',
    ).select_related('renewed_to')

    for record in renewal_records:
        if record.renewed_to:
            renewal_links[str(record.pk)] = str(record.renewed_to.pk)

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = 'Activity History'

    headers = [
        'Activity Type',
        'Item Name',
        'Reference Number',
        'Category',
        'Owner Name',
        'Owner Reference',
        'Performed By',
        'Date & Time',
        'Activity Details',
        'Previous Values',
        'Updated Values',
        'Related Renewal Record ID',
    ]

    worksheet.append(headers)

    for activity in activities:
        old_values = (
            activity.old_values
            if isinstance(activity.old_values, dict)
            else {}
        )
        new_values = (
            activity.new_values
            if isinstance(activity.new_values, dict)
            else {}
        )

        # Use the available snapshot for the main item details.
        snapshot = new_values or old_values

        # For modifications, include only fields that actually changed.
        if activity.action == 'update':
            previous_changes = {}
            updated_changes = {}

            for key in dict.fromkeys(
                list(old_values.keys()) + list(new_values.keys())
            ):
                if old_values.get(key) != new_values.get(key):
                    previous_changes[key] = old_values.get(key)
                    updated_changes[key] = new_values.get(key)

            previous_text = format_snapshot(previous_changes)
            updated_text = format_snapshot(updated_changes)

        elif activity.action == 'create':
            previous_text = '-'
            updated_text = format_snapshot(new_values)

        else:
            previous_text = format_snapshot(old_values)
            updated_text = '-'

        # For a renewal event, link to the newly created record.
        related_record_id = ''

        if activity.action == 'renew':
            renewal_record = renewal_records.filter(
                renewed_to__isnull=False,
            ).first()

            if renewal_record and renewal_record.renewed_to:
                related_record_id = str(renewal_record.renewed_to.pk)

        if not related_record_id:
            related_record_id = (
                    new_values.get('previous_version_id')
                    or old_values.get('previous_version_id')
                    or ''
            )

        # For a newly created renewed item, link to its previous record.
        if not related_record_id:
            related_record_id = (
                new_values.get('previous_version_id')
                or old_values.get('previous_version_id')
                or ''
            )

        worksheet.append([
            action_labels.get(activity.action, activity.action),
            format_value(snapshot.get('item_name')),
            format_value(snapshot.get('reference_number')),
            format_value(snapshot.get('category_name')),
            format_value(snapshot.get('owner_name')),
            format_value(snapshot.get('owner_ref')),
            str(activity.user) if activity.user else 'Deleted User',
            timezone.localtime(activity.created_at).strftime(
                '%d %b %Y, %I:%M %p'
            ),
            activity.description or '-',
            previous_text,
            updated_text,
            str(related_record_id) if related_record_id else '-',
        ])

    # Basic spreadsheet formatting.
    worksheet.freeze_panes = 'A2'
    worksheet.auto_filter.ref = worksheet.dimensions

    column_widths = {
        'A': 16,
        'B': 25,
        'C': 20,
        'D': 20,
        'E': 22,
        'F': 20,
        'G': 25,
        'H': 23,
        'I': 45,
        'J': 55,
        'K': 55,
        'L': 40,
    }

    for column, width in column_widths.items():
        worksheet.column_dimensions[column].width = width

    for row in worksheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = cell.alignment.copy(wrap_text=True)

    output = BytesIO()
    workbook.save(output)
    output.seek(0)

    response = HttpResponse(
        output.getvalue(),
        content_type=(
            'application/vnd.openxmlformats-officedocument.'
            'spreadsheetml.sheet'
        ),
    )

    response['Content-Disposition'] = (
        f'attachment; filename="item_{item.pk}_activity_history.xlsx"'
    )

    return response


@login_required
def owner_search(request, organization_id):
    if request.method != 'GET':
        return JsonResponse(
            {'error': 'GET requests only.'},
            status=405,
        )

    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_edit_items(request.user, organization):
        raise PermissionDenied

    query = request.GET.get('q', '').strip()

    if len(query) < 2:
        return JsonResponse({'results': []})

    owners = (
        Owner.objects
        .filter(
            organization=organization,
            is_active=True,
        )
        .filter(
            Q(name__icontains=query)
            | Q(primary_email__icontains=query)
        )
        .order_by('name', 'owner_ref')[:10]
    )

    return JsonResponse({
        'results': [
            {
                'id': owner.pk,
                'name': owner.name,
                'email': owner.primary_email,
                'owner_ref': owner.owner_ref,
            }
            for owner in owners
        ]
    })

@login_required
def item_create(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_edit_items(request.user, organization):
        raise PermissionDenied

    if request.method == 'POST':
        _check_posted_category_access(request, organization)

    form = RenewalItemForm(
        request.POST or None,
        organization=organization,
        user=request.user,
    )

    role = get_user_role(request.user, organization)

    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            item = form.save(commit=False)
            item.organization = organization
            item.created_by = request.user
            item.save()

            AuditLog.record(
                organization=organization,
                user=request.user,
                action='create',
                model_name='RenewalItem',
                record_id=item.id,
                new_values=item.to_snapshot_dict(),
                description=f'Created renewal item: {item.item_name}',
            )

        messages.success(request, 'Renewal item created successfully.')
        return redirect(
            'tracker:item_detail',
            organization_id=organization.id,
            pk=item.pk,
        )

    return render(request, 'tracker/item_form.html', {
        'form': form,
        'role': role,
        'organization': organization,
        'title': 'Add Renewal Item',
    })


@login_required
def item_edit(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_edit_items(request.user, organization):
        raise PermissionDenied

    item = get_object_or_404(
        RenewalItem,
        pk=pk,
        organization=organization,
    )

    if not can_access_category(request.user, organization, item.category):
        raise PermissionDenied

    if request.method == 'POST':
        _check_posted_category_access(request, organization)

    role = get_user_role(request.user, organization)

    form = RenewalItemForm(
        request.POST or None,
        instance=item,
        organization=organization,
        user=request.user,
    )

    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            old_values = item.to_snapshot_dict()

            RenewalHistory.capture_from_item(
                item,
                action='edit',
                actor=request.user,
                notes='Item details edited.',
            )

            updated_item = form.save(commit=False)
            updated_item.organization = organization
            updated_item.save()

            AuditLog.record(
                organization=organization,
                user=request.user,
                action='update',
                model_name='RenewalItem',
                record_id=item.id,
                old_values=old_values,
                new_values=updated_item.to_snapshot_dict(),
                description=f'Updated renewal item: {updated_item.item_name}',
            )

        messages.success(request, 'Renewal item updated successfully.')
        return redirect(
            'tracker:item_detail',
            organization_id=organization.id,
            pk=item.pk,
        )

    return render(request, 'tracker/item_form.html', {
        'form': form,
        'role': role,
        'organization': organization,
        'title': 'Edit Renewal Item',
    })


@login_required
@require_POST
def item_delete(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_edit_items(request.user, organization):
        raise PermissionDenied

    item = get_object_or_404(
        RenewalItem,
        pk=pk,
        organization=organization,
    )

    if not can_access_category(request.user, organization, item.category):
        raise PermissionDenied

    with transaction.atomic():
        old_values = item.to_snapshot_dict()

        RenewalHistory.capture_from_item(
            item,
            action='delete',
            actor=request.user,
            notes='Item deleted.',
        )

        AuditLog.record(
            organization=organization,
            user=request.user,
            action='delete',
            model_name='RenewalItem',
            record_id=item.id,
            old_values=old_values,
            description=f'Deleted renewal item: {item.item_name}',
        )

        item.delete()

    messages.success(request, 'Renewal item deleted successfully.')
    return redirect('tracker:item_list', organization_id=organization.id)


@login_required
def item_renew(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_edit_items(request.user, organization):
        raise PermissionDenied

    item = get_object_or_404(
        RenewalItem,
        pk=pk,
        organization=organization,
    )

    if not can_access_category(request.user, organization, item.category):
        raise PermissionDenied

    if request.method == 'POST':
        _check_posted_category_access(request, organization)

    # An item that already has a newer version cannot be renewed again.
    if item.status not in ['active', 'expired'] or item.next_versions.exists():
        messages.error(
            request,
            'This item can no longer be renewed.',
        )
        return redirect(
            'tracker:item_detail',
            organization_id=organization.id,
            pk=item.pk,
        )

    role = get_user_role(request.user, organization)

    initial = {
        'item_name': item.item_name,
        'category': item.category_id,
        'reference_number': item.reference_number,
        'issue_date': date.today(),
        'issuing_authority': item.issuing_authority,
        'description': item.description,
        'owner': item.owner_id,
        'renewal_cost': item.renewal_cost,
        'currency': item.currency,
    }

    form = RenewalItemForm(
        request.POST or None,
        organization=organization,
        user=request.user,
        initial=initial,
    )

    # Include inactive categories belonging to this organization that user can access.
    form.fields['category'].queryset = get_permitted_categories(
        request.user,
        organization,
        include_inactive=True,
    )

    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            old_item = get_object_or_404(
                RenewalItem.objects.select_for_update(),
                pk=pk,
                organization=organization,
            )

            # Recheck after acquiring the lock to prevent duplicate renewals.
            if (
                old_item.status not in ['active', 'expired']
                or old_item.next_versions.exists()
            ):
                messages.error(
                    request,
                    'This item can no longer be renewed.',
                )
                return redirect(
                    'tracker:item_detail',
                    organization_id=organization.id,
                    pk=old_item.pk,
                )

            old_values = old_item.to_snapshot_dict()

            new_item = form.save(commit=False)
            new_item.organization = organization
            new_item.created_by = request.user
            new_item.previous_version = old_item
            new_item.status = 'active'
            new_item.save()

            # Mark the previous item as renewed.
            old_item.status = 'renewed'
            old_item.save(update_fields=['status'])

            RenewalHistory.capture_from_item(
                old_item,
                action='renew',
                actor=request.user,
                renewed_to=new_item,
                notes='Item renewed. A new record was created.',
            )

            # Keep the old item's original status unchanged.
            AuditLog.record(
                organization=organization,
                user=request.user,
                action='renew',
                model_name='RenewalItem',
                record_id=old_item.id,
                old_values=old_values,
                new_values=old_item.to_snapshot_dict(),
                description=(
                    f'Renewed item: {old_item.item_name}. '
                    f'New record ID: {new_item.id}'
                ),
            )

            AuditLog.record(
                organization=organization,
                user=request.user,
                action='create',
                model_name='RenewalItem',
                record_id=new_item.id,
                new_values=new_item.to_snapshot_dict(),
                description=(
                    f'Created renewed record for: {old_item.item_name}'
                ),
            )

        messages.success(request, 'Item renewed successfully.')
        return redirect(
            'tracker:item_detail',
            organization_id=organization.id,
            pk=new_item.pk,
        )

    return render(request, 'tracker/item_form.html', {
        'form': form,
        'role': role,
        'organization': organization,
        'title': 'Renew Item',
    })

@login_required
@require_POST
def item_cancel(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_edit_items(request.user, organization):
        raise PermissionDenied

    with transaction.atomic():
        item = get_object_or_404(
            RenewalItem.objects.select_for_update(),
            pk=pk,
            organization=organization,
        )

        if not can_access_category(request.user, organization, item.category):
            raise PermissionDenied

        if item.status not in ['active', 'expired']:
            messages.error(
                request,
                'Only active or expired items can be cancelled.',
            )
            return redirect(
                'tracker:item_detail',
                organization_id=organization.id,
                pk=item.pk,
            )

        old_values = item.to_snapshot_dict()

        RenewalHistory.capture_from_item(
            item,
            action='cancel',
            actor=request.user,
            notes='Item cancellation recorded.',
        )

        item.status = 'cancelled'
        item.save(update_fields=['status', 'updated_at'])

        AuditLog.record(
            organization=organization,
            user=request.user,
            action='cancel',
            model_name='RenewalItem',
            record_id=item.id,
            old_values=old_values,
            new_values=item.to_snapshot_dict(),
            description=f'Cancelled item: {item.item_name}',
        )

    messages.success(request, 'Item cancelled successfully.')
    return redirect(
        'tracker:item_detail',
        organization_id=organization.id,
        pk=item.pk,
    )


@login_required
def item_import(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_manage_items(request.user, organization):
        raise PermissionDenied

    session_key = f'excel_import_{organization.id}'

    role = get_user_role(request.user, organization)

    if request.method == 'POST':
        action = request.POST.get('action')

        # STEP 1: Upload and preview Excel file
        if action == 'preview':
            form = ExcelImportForm(request.POST, request.FILES)

            if not form.is_valid():
                return render(request, 'tracker/item_import.html', {
                    'organization': organization,
                    'form': form,
                })

            valid_rows, errors = validate_excel_file(
                form.cleaned_data['excel_file'],
                organization,
            )

            if not valid_rows and not errors:
                errors = ['The Excel file contains no item records.']

            # Do not allow confirmation if any row has errors.
            if errors:
                request.session.pop(session_key, None)
                preview_rows = []
                can_confirm = False

            else:
                # Store validated rows in the session.
                # Dates and Decimal values are converted to strings
                # because session data must be JSON serializable.
                stored_rows = [
                    {
                        **row,
                        'issue_date': (
                            row['issue_date'].isoformat()
                            if row['issue_date'] else None
                        ),
                        'due_date': row['due_date'].isoformat(),
                        'renewal_cost': (
                            str(row['renewal_cost'])
                            if row['renewal_cost'] is not None
                            else None
                        ),
                    }
                    for row in valid_rows
                ]

                request.session[session_key] = {
                    'user_id': request.user.pk,
                    'organization_id': organization.pk,
                    'rows': stored_rows,
                }

                # Get category names for displaying the preview.
                category_ids = {
                    row['category_id'] for row in valid_rows
                }

                category_names = {
                    category.id: category.name
                    for category in Category.objects.filter(
                        organization=organization,
                        id__in=category_ids,
                    )
                }

                preview_rows = [
                    {
                        **row,
                        'category_name': category_names.get(
                            row['category_id'],
                            'Unknown',
                        ),
                    }
                    for row in valid_rows
                ]

                can_confirm = bool(valid_rows)

            return render(request, 'tracker/item_import.html', {
                'organization': organization,
                'form': ExcelImportForm(),
                'preview_rows': preview_rows,
                'errors': errors,
                'role': role,
                'can_confirm': can_confirm,
            })

        # STEP 2: Confirm and import the validated records
        elif action == 'confirm':
            import_data = request.session.get(session_key)

            # Check that the preview belongs to this user and organization.
            if (
                not import_data
                or import_data.get('user_id') != request.user.pk
                or import_data.get('organization_id') != organization.pk
                or not import_data.get('rows')
            ):
                request.session.pop(session_key, None)

                messages.error(
                    request,
                    'Import preview expired. Please upload the file again.',
                )

                return redirect(
                    'tracker:item_import',
                    organization_id=organization.id,
                )

            stored_rows = import_data['rows']

            try:
                rows_to_import = [
                    {
                        **row,
                        'issue_date': (
                            date.fromisoformat(row['issue_date'])
                            if row['issue_date'] else None
                        ),
                        'due_date': date.fromisoformat(row['due_date']),
                        'renewal_cost': (
                            Decimal(row['renewal_cost'])
                            if row['renewal_cost'] is not None
                            else None
                        ),
                    }
                    for row in stored_rows
                ]

                imported_count = import_renewal_items(
                    rows_to_import,
                    organization,
                    request.user,
                )

            except Exception:
                messages.error(
                    request,
                    'Import failed. No items were imported. '
                    'Please check the file and try again.',
                )

                return redirect(
                    'tracker:item_import',
                    organization_id=organization.id,
                )

            request.session.pop(session_key, None)

            messages.success(
                request,
                f'{imported_count} renewal items imported successfully.',
            )

            return redirect(
                'tracker:item_list',
                organization_id=organization.id,
            )

    # Initial page load
    form = ExcelImportForm()

    return render(request, 'tracker/item_import.html', {
        'organization': organization,
        'form': form,
    })

# ---------------------------------------------------------------------
# Audit Logs
# ---------------------------------------------------------------------


AUDIT_DATE_RANGES = [
    ('today', 'Today'),
    ('last_7_days', 'Last 7 days'),
    ('last_30_days', 'Last 30 days'),
    ('this_month', 'This month'),
    ('this_year', 'This year'),
    ('custom', 'Custom'),
]

AUDIT_LEVEL_MODEL_NAMES = {
    'organization': [
        'User',
        'Owner',
        'OrganizationOwner',
        'OwnerType',
        'OrganizationMembership',
        'NotificationSchedule',
        'NotificationContact',
        'NotificationPreference',
    ],
    'category': [
        'Category',
        'CategoryOwner',
        'MembershipCategoryPermission',
    ],
    'document': [
        'RenewalItem',
        'Document',
    ],
}

AUDIT_LEVEL_LABELS = {
    'organization': 'Organization-level',
    'category': 'Category-level',
    'document': 'Document-level',
}

ALL_AUDIT_LEVELS = list(AUDIT_LEVEL_MODEL_NAMES)


def _audit_log_level(model_name):
    for level, model_names in AUDIT_LEVEL_MODEL_NAMES.items():
        if model_name in model_names:
            return level

    return None


def _audit_log_level_label(model_name):
    level = _audit_log_level(model_name)
    return AUDIT_LEVEL_LABELS.get(level, 'Unknown')


def _audit_log_record_name(log):
    """Return a readable record name from available snapshots."""
    snapshots = (log.new_values, log.old_values)

    for snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue

        for field in (
            'item_name',
            'name',
            'owner_name',
            'title',
            'email',
            'username',
        ):
            value = snapshot.get(field)
            if value:
                return str(value)

    return log.record_id


def _get_audit_log_data(request, organization_id=None):
    user = request.user
    selected_organization = ''

    # Super User: access logs across all active organizations.
    if user.is_application_superuser:
        organizations = Organization.objects.filter(is_active=True)

        selected_organization = request.GET.get(
            'organization', ''
        ).strip()

        if organization_id:
            organization = get_object_or_404(
                organizations,
                pk=organization_id,
            )
            logs = AuditLog.objects.filter(
                organization=organization
            )
            selected_organization = str(organization.pk)

        else:
            organization = None
            logs = AuditLog.objects.filter(
                organization__in=organizations
            )

            if selected_organization.isdigit():
                if organizations.filter(
                    pk=int(selected_organization)
                ).exists():
                    logs = logs.filter(
                        organization_id=int(selected_organization)
                    )
                else:
                    selected_organization = ''

        role = 'Super User'

    # Company Admin: access only their assigned organization.
    else:
        if not organization_id:
            raise PermissionDenied

        organization = get_object_or_404(
            Organization.objects.filter(
                memberships__user=user,
                memberships__role='company_admin',
                memberships__is_active=True,
                is_active=True,
            ).distinct(),
            pk=organization_id,
        )

        organizations = Organization.objects.filter(
            pk=organization.pk
        )
        logs = AuditLog.objects.filter(
            organization=organization
        )
        role = 'Company Admin'

    base_logs = logs

    # Date range.
    date_range = request.GET.get(
        'date_range', 'last_30_days'
    ).strip()

    if date_range not in dict(AUDIT_DATE_RANGES):
        date_range = 'last_30_days'

    today = timezone.localdate()
    start_date = ''
    end_date = ''

    if date_range == 'today':
        start_date = today
        end_date = today

    elif date_range == 'last_7_days':
        start_date = today - timedelta(days=6)
        end_date = today

    elif date_range == 'last_30_days':
        start_date = today - timedelta(days=29)
        end_date = today

    elif date_range == 'this_month':
        start_date = today.replace(day=1)
        end_date = today

    elif date_range == 'this_year':
        start_date = today.replace(month=1, day=1)
        end_date = today

    elif date_range == 'custom':
        start_date = parse_date(
            request.GET.get('start_date', '').strip()
        )
        end_date = parse_date(
            request.GET.get('end_date', '').strip()
        )

        # Ignore an invalid date range.
        if start_date and end_date and start_date > end_date:
            start_date = ''
            end_date = ''

    # Use timezone-aware datetime boundaries.
    current_timezone = timezone.get_current_timezone()

    if start_date:
        start_datetime = timezone.make_aware(
            datetime.combine(start_date, datetime.min.time()),
            current_timezone,
        )
        logs = logs.filter(created_at__gte=start_datetime)

    if end_date:
        end_exclusive = timezone.make_aware(
            datetime.combine(
                end_date + timedelta(days=1),
                datetime.min.time(),
            ),
            current_timezone,
        )
        logs = logs.filter(created_at__lt=end_exclusive)

    # User filter.
    selected_user = request.GET.get('user', '').strip()

    if selected_user.isdigit():
        logs = logs.filter(user_id=int(selected_user))
    else:
        selected_user = ''

    # Audit level filter.
    if 'audit_level_filter' in request.GET:
        selected_audit_levels = [
            level
            for level in request.GET.getlist('audit_level')
            if level in ALL_AUDIT_LEVELS
        ]
    else:
        selected_audit_levels = ALL_AUDIT_LEVELS.copy()

    selected_model_names = [
        model_name
        for level in selected_audit_levels
        for model_name in AUDIT_LEVEL_MODEL_NAMES[level]
    ]

    if selected_model_names:
        logs = logs.filter(model_name__in=selected_model_names)
    else:
        logs = logs.none()

    # Action filter.
    action = request.GET.get('action', '').strip()

    if action not in dict(AuditLog.ACTION_CHOICES):
        action = ''

    if action:
        logs = logs.filter(action=action)

    # Search.
    search = request.GET.get('q', '').strip()

    if search:
        logs = logs.filter(
            Q(description__icontains=search)
            | Q(model_name__icontains=search)
            | Q(record_id__icontains=search)
            | Q(new_values__item_name__icontains=search)
            | Q(old_values__item_name__icontains=search)
            | Q(new_values__reference_number__icontains=search)
            | Q(old_values__reference_number__icontains=search)
            | Q(new_values__owner_name__icontains=search)
            | Q(old_values__owner_name__icontains=search)
        )

    logs = logs.select_related(
        'organization',
        'user',
    ).order_by('-created_at', '-pk')

    # User dropdown options use the organization scope,
    # not the currently selected filters.
    users = User.objects.filter(
        audit_logs__in=base_logs
    ).distinct().order_by('email', 'username')

    context = {
        'organization': organization,
        'organizations': organizations,
        'selected_organization': selected_organization,
        'role': role,
        'action_choices': AuditLog.ACTION_CHOICES,
        'date_range_choices': AUDIT_DATE_RANGES,
        'users': users,
        'selected_user': selected_user,
        'selected_action': action,
        'selected_audit_levels': selected_audit_levels,
        'date_range': date_range,
        'start_date': (
            start_date.isoformat() if start_date else ''
        ),
        'end_date': (
            end_date.isoformat() if end_date else ''
        ),
        'search': search,
        'total_count': logs.count(),
        'is_global_audit_view': (
            user.is_application_superuser
            and organization is None
        ),
    }

    return logs, context


def _audit_log_record_name(log):
    for snapshot in (log.new_values, log.old_values):
        if not isinstance(snapshot, dict):
            continue

        for key in ('item_name', 'owner_name', 'name', 'title'):
            value = snapshot.get(key)
            if value:
                return value

    return log.record_id or '—'


@login_required
def audit_log_list(request, organization_id=None):
    logs, context = _get_audit_log_data(
        request,
        organization_id,
    )

    paginator = Paginator(logs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    for log in page_obj:
        log.audit_level_display = _audit_log_level_label(
            log.model_name
        )

    context['logs'] = page_obj
    context['page_obj'] = page_obj
    context['is_paginated'] = page_obj.has_other_pages()

    return render(
        request,
        'tracker/audit_log_list.html',
        context,
    )

    for log in page_obj.object_list:
        log.audit_record_name = _audit_log_record_name(log)


def _audit_log_export_rows(logs):
    for log in logs.iterator():
        username = 'Deleted user'

        if log.user:
            username = (
                log.user.email
                or log.user.user_id
                or log.user.username
            )

        yield [
            timezone.localtime(log.created_at).strftime(
                '%Y-%m-%d %H:%M:%S'
            ),
            log.organization.name,
            username,
            log.get_action_display(),
            _audit_log_level_label(log.model_name),
            _audit_log_record_name(log),
            log.record_id,
            log.description or '',
            json.dumps(
                log.old_values,
                ensure_ascii=False,
                default=str,
            ) if log.old_values else '',
            json.dumps(
                log.new_values,
                ensure_ascii=False,
                default=str,
            ) if log.new_values else '',
        ]


def _safe_audit_export_value(value):
    if isinstance(value, str) and value.startswith(
        ('=', '+', '-', '@', '\t', '\r')
    ):
        return "'" + value

    return value


@login_required
def audit_log_export_csv(request, organization_id=None):
    logs, context = _get_audit_log_data(
        request,
        organization_id,
    )

    response = HttpResponse(
        content_type='text/csv; charset=utf-8'
    )
    response.write('\ufeff')

    response['Content-Disposition'] = (
        'attachment; filename="audit_logs.csv"'
    )

    writer = csv.writer(response)

    writer.writerow([
        'Date & Time',
        'Organization',
        'User',
        'Action',
        'Audit Level',
        'Record',
        'Record ID',
        'Description',
        'Previous Values',
        'New Values',
    ])

    for row in _audit_log_export_rows(logs):
        writer.writerow([
            _safe_audit_export_value(value)
            for value in row
        ])

    return response



@login_required
def category_management(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not is_company_admin(request.user, organization):
        messages.error(request, 'You do not have permission to manage category access.')
        return redirect('tracker:category_list', organization_id=organization.id)

    memberships = (
        OrganizationMembership.objects
        .filter(
            organization=organization,
            is_active=True,
            role__in=['regular_user', 'viewer'],
        )
        .select_related('user')
        .order_by('user__first_name', 'user__last_name')
    )

    membership_rows = [
        {
            'membership': membership,
            'form': CategoryAccessForm(
                organization=organization,
                membership=membership,
            ),
        }
        for membership in memberships
    ]

    return render(
        request,
        'tracker/category_management.html',
        {
            'organization': organization,
            'membership_rows': membership_rows,
        },
    )


@login_required
@require_POST
def update_category_access(request, organization_id, membership_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not is_company_admin(request.user, organization):
        messages.error(request, 'You do not have permission to manage category access.')
        return redirect('tracker:category_list', organization_id=organization.id)

    membership = get_object_or_404(
        OrganizationMembership,
        pk=membership_id,
        organization=organization,
        is_active=True,
        role__in=['regular_user', 'viewer'],
    )

    form = CategoryAccessForm(
        request.POST,
        organization=organization,
        membership=membership,
    )

    if not form.is_valid():
        messages.error(
            request,
            ' '.join(
                error
                for errors in form.errors.values()
                for error in errors
            ),
        )
        return redirect(
            'tracker:category_management',
            organization_id=organization.id,
        )

    access_type = form.cleaned_data['access_type']
    selected_categories = form.cleaned_data['categories']

    old_values = {
        'access_type': (
            'all' if membership.has_all_categories else 'selected'
        ),
        'categories': list(
            membership.category_permissions
            .select_related('category')
            .values_list('category__name', flat=True)
        ),
    }

    with transaction.atomic():
        if access_type == 'all':
            membership.has_all_categories = True
            membership.save(update_fields=['has_all_categories'])

            membership.category_permissions.all().delete()

            new_values = {
                'access_type': 'all',
                'categories': [],
            }

        else:
            membership.has_all_categories = False
            membership.save(update_fields=['has_all_categories'])

            membership.category_permissions.all().delete()

            MembershipCategoryPermission.objects.bulk_create([
                MembershipCategoryPermission(
                    membership=membership,
                    category=category,
                    granted_by=request.user,
                )
                for category in selected_categories
            ])

            new_values = {
                'access_type': 'selected',
                'categories': list(
                    selected_categories.values_list('name', flat=True)
                ),
            }

        if old_values != new_values:
            AuditLog.record(
                organization=organization,
                user=request.user,
                action='update',
                model_name='OrganizationMembership',
                record_id=str(membership.pk),
                old_values=old_values,
                new_values=new_values,
                description=(
                    f'Updated category access for {membership.user}.'
                ),
            )

    messages.success(request, 'Category access updated successfully.')

    return redirect(
        'tracker:category_management',
        organization_id=organization.id,
    )
