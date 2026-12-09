from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from organizations.models import Organization, OrganizationMembership

from .forms import CategoryForm, RenewalItemForm
from .models import AuditLog, Category, RenewalHistory, RenewalItem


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


# ---------------- CATEGORY MANAGEMENT ----------------

@login_required
def category_list(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    categories = Category.objects.filter(
        organization=organization,
    ).order_by('name')

    return render(request, 'tracker/category_list.html', {
        'organization': organization,
        'categories': categories,
        'can_manage': can_manage_categories(request.user, organization),
    })


@login_required
def category_create(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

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

    form = CategoryForm(request.POST or None, instance=category)

    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Category updated successfully.')
        return redirect('tracker:category_list', organization_id=organization.id)

    return render(request, 'tracker/category_form.html', {
        'form': form,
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
        RenewalItem.objects.select_related('category', 'created_by'),
        pk=pk,
        organization=organization,
    )

    return render(request, 'tracker/item_detail.html', {
        'organization': organization,
        'item': item,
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
