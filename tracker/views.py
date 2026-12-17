from decimal import Decimal
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from organizations.models import Organization, OrganizationMembership

from .forms import CategoryForm, RenewalItemForm, ExcelImportForm
from .models import AuditLog, Category, RenewalHistory, RenewalItem
from .import_services import validate_excel_file, import_renewal_items

def get_accessible_organizations(user):
    if user.is_application_superuser:
        return Organization.objects.filter(is_active=True)

    return Organization.objects.filter(
        memberships__user=user,
        memberships__is_active=True,
        is_active=True,
    ).distinct()


def can_manage_categories(user, organization):
    if user.is_application_superuser:
        return True

    return OrganizationMembership.objects.filter(
        user=user,
        organization=organization,
        role='company_admin',
        is_active=True,
    ).exists()


def can_manage_items(user, organization):
    return can_manage_categories(user, organization)


def can_edit_items(user, organization):
    if user.is_application_superuser:
        return True

    return OrganizationMembership.objects.filter(
        user=user,
        organization=organization,
        role__in=['company_admin', 'regular_user'],
        is_active=True,
    ).exists()

def get_user_role(user, organization):
    if user.is_application_superuser:
        return 'Super User'

    membership = get_object_or_404(
        OrganizationMembership,
        user=user,
        organization=organization,
        is_active=True,
    )
    return membership.get_role_display()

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

    categories = Category.objects.filter(
        organization=organization,
    ).order_by('name')

    return render(request, 'tracker/category_list.html', {
        'organization': organization,
        'role': role,
        'categories': categories,
        'can_manage': can_manage_categories(request.user, organization),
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


# ---------------- RENEWAL ITEM MANAGEMENT ----------------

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

    items = RenewalItem.objects.filter(
        organization=organization,
    ).select_related('category', 'created_by')

    search = request.GET.get('q', '').strip()
    category_id = request.GET.get('category', '').strip()
    status = request.GET.get('status', '').strip()

    if search:
        items = items.filter(
            Q(item_name__icontains=search)
            | Q(reference_number__icontains=search)
            | Q(owner_name__icontains=search)
            | Q(issuing_authority__icontains=search)
        )

    if category_id.isdigit():
        items = items.filter(category_id=category_id)

    valid_statuses = dict(RenewalItem.STATUS_CHOICES)
    if status in valid_statuses:
        items = items.filter(status=status)

    return render(request, 'tracker/item_list.html', {
        'organization': organization,
        'items': items,
        'role': role,
        'categories': Category.objects.filter(
            organization=organization,
        ).order_by('name'),
        'search': search,
        'selected_category': category_id,
        'selected_status': status,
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
        ).prefetch_related(
            'documents',
            'history_entries__renewed_to',
            'next_versions',
        ),
        pk=pk,
        organization=organization,
    )

    role = get_user_role(request.user, organization)

    renewal_history = item.history_entries.select_related(
        'renewed_to',
        'renewed_by',
    ).all()

    next_versions = item.next_versions.all()

    return render(request, 'tracker/item_detail.html', {
        'organization': organization,
        'item': item,
        'role': role,
        'renewal_history': renewal_history,
        'next_versions': next_versions,
        'can_manage': can_manage_items(request.user, organization),
        'can_edit': can_edit_items(request.user, organization),
    })


@login_required
def item_create(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_manage_items(request.user, organization):
        raise PermissionDenied

    form = RenewalItemForm(
        request.POST or None,
        organization=organization,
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

    role = get_user_role(request.user, organization)

    form = RenewalItemForm(
        request.POST or None,
        instance=item,
        organization=organization,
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

    if not can_manage_items(request.user, organization):
        raise PermissionDenied

    item = get_object_or_404(
        RenewalItem,
        pk=pk,
        organization=organization,
    )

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

    if item.status not in ['active', 'expired']:
        messages.error(request, 'Only active or expired items can be renewed.')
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
        'owner_name': item.owner_name,
        'owner_email': item.owner_email,
        'renewal_cost': item.renewal_cost,
        'currency': item.currency,
    }

    form = RenewalItemForm(
        request.POST or None,
        organization=organization,
        initial=initial,
    )

    # Include inactive categories belonging to this organization.
    form.fields['category'].queryset = Category.objects.filter(
        organization=organization,
    ).order_by('name')

    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            old_item = get_object_or_404(
                RenewalItem.objects.select_for_update(),
                pk=pk,
                organization=organization,
            )

            if old_item.status not in ['active', 'expired']:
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

            RenewalHistory.capture_from_item(
                old_item,
                action='renew',
                actor=request.user,
                renewed_to=new_item,
                notes='Item renewed. A new record was created.',
            )

            old_item.status = 'renewed'
            old_item.save(update_fields=['status', 'updated_at'])

            AuditLog.record(
                organization=organization,
                user=request.user,
                action='renew',
                model_name='RenewalItem',
                record_id=old_item.id,
                old_values=old_values,
                new_values=old_item.to_snapshot_dict(),
                description=f'Renewed item: {old_item.item_name}. '
                            f'New record ID: {new_item.id}',
            )

            AuditLog.record(
                organization=organization,
                user=request.user,
                action='create',
                model_name='RenewalItem',
                record_id=new_item.id,
                new_values=new_item.to_snapshot_dict(),
                description=f'Created renewed record for: {old_item.item_name}',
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



@login_required
def audit_log_list(request, organization_id=None):
    user = request.user
    selected_organization = ''

    # Super User: can view logs across all active organizations.
    if user.is_application_superuser:
        organizations = Organization.objects.filter(is_active=True)
        selected_organization = request.GET.get('organization', '').strip()

        if organization_id:
            organization = get_object_or_404(
                organizations,
                pk=organization_id,
            )
            logs = AuditLog.objects.filter(organization=organization)
        else:
            organization = None
            logs = AuditLog.objects.filter(
                organization__in=organizations
            )

            if selected_organization.isdigit():
                logs = logs.filter(
                    organization_id=int(selected_organization)
                )

        role = 'Super User'

    # Company Admin: restricted to their assigned organization.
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

        organizations = Organization.objects.filter(pk=organization.pk)
        logs = AuditLog.objects.filter(organization=organization)
        role = 'Company Admin'

    # Filters
    action = request.GET.get('action', '').strip()
    username = request.GET.get('user', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()
    search = request.GET.get('q', '').strip()

    if action in dict(AuditLog.ACTION_CHOICES):
        logs = logs.filter(action=action)

    if username:
        logs = logs.filter(
            Q(user__email__icontains=username)
            | Q(user__user_id__icontains=username)
            | Q(user__username__icontains=username)
        )

    if start_date:
        parsed_start = parse_date(start_date)
        if parsed_start:
            logs = logs.filter(created_at__date__gte=parsed_start)

    if end_date:
        parsed_end = parse_date(end_date)
        if parsed_end:
            logs = logs.filter(created_at__date__lte=parsed_end)

    if search:
        logs = logs.filter(
            Q(description__icontains=search)
            | Q(model_name__icontains=search)
            | Q(record_id__icontains=search)
        )

    logs = logs.select_related(
        'organization',
        'user',
    ).order_by('-created_at')

    return render(request, 'tracker/audit_log_list.html', {
        'organization': organization,
        'organizations': organizations,
        'selected_organization': selected_organization,
        'logs': logs,
        'role': role,
        'action_choices': AuditLog.ACTION_CHOICES,
        'selected_action': action,
        'username': username,
        'start_date': start_date,
        'end_date': end_date,
        'search': search,
        'is_global_audit_view': user.is_application_superuser
        and organization is None,
    })
