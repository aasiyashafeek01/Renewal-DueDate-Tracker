from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from organizations.models import Organization
from organizations.permissions import (
    can_manage_owner_types,
    can_manage_owners,
    get_accessible_organizations,
    get_user_role_display,
)
from tracker.models import AuditLog

from .forms import OrganizationOwnersForm, OwnerForm, OwnerTypeForm
from .models import OrganizationOwner, Owner, OwnerType
from .services import sync_organization_owners, sync_owner_updates_to_notifications


def _get_accessible_org_or_404(user, organization_id):
    accessible = get_accessible_organizations(user)
    return get_object_or_404(accessible, pk=organization_id, is_active=True)


def _owner_snapshot(owner):
    return {
        'owner_ref': owner.owner_ref,
        'name': owner.name,
        'owner_type': owner.owner_type.name if owner.owner_type_id else '',
        'is_category_level_owner': owner.is_category_level_owner,
        'email_alert_type': owner.email_alert_type,
        'primary_email': owner.primary_email,
        'primary_mobile': owner.primary_mobile,
        'whatsapp_number': owner.whatsapp_number,
        'secondary_email': owner.secondary_email,
        'secondary_mobile': owner.secondary_mobile,
        'is_active': owner.is_active,
    }


@login_required
@require_http_methods(["GET"])
def owner_list(request, organization_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    role = get_user_role_display(request.user, organization)

    query = request.GET.get('q', '').strip()
    owner_type_id = request.GET.get('owner_type', '').strip()
    status_filter = request.GET.get('status', 'active').strip()

    owners = (
        Owner.objects
        .filter(organization=organization)
        .select_related('owner_type')
    )
    if status_filter == 'active':
        owners = owners.filter(is_active=True)
    elif status_filter == 'inactive':
        owners = owners.filter(is_active=False)

    if owner_type_id.isdigit():
        owners = owners.filter(owner_type_id=int(owner_type_id))

    if query:
        owners = owners.filter(
            Q(name__icontains=query) | Q(owner_ref__icontains=query)
        )

    owners = owners.order_by('name', 'owner_ref')
    owner_types = OwnerType.objects.filter(organization=organization).order_by('name')
    company_owners = OrganizationOwner.objects.filter(
        organization=organization,
    ).select_related('owner')

    return render(
        request,
        'owners/owner_list.html',
        {
            'organization': organization,
            'role': role,
            'owners': owners,
            'owner_types': owner_types,
            'company_owners': company_owners,
            'query': query,
            'selected_owner_type': owner_type_id,
            'status_filter': status_filter,
            'can_manage': can_manage_owners(request.user, organization),
            'can_manage_types': can_manage_owner_types(request.user, organization),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def owner_create(request, organization_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    if not can_manage_owners(request.user, organization):
        raise PermissionDenied

    if request.method == 'POST':
        form = OwnerForm(request.POST, organization=organization)
        if form.is_valid():
            with transaction.atomic():
                owner = form.save(commit=False)
                owner.organization = organization
                owner.save()
                AuditLog.record(
                    organization=organization,
                    user=request.user,
                    action='create',
                    model_name='Owner',
                    record_id=owner.id,
                    new_values=_owner_snapshot(owner),
                    description=f'Created owner "{owner.name}" ({owner.owner_ref}).',
                )
            messages.success(
                request,
                f'Owner "{owner.name}" ({owner.owner_ref}) created successfully.',
            )
            return redirect('owners:owner_list', organization_id=organization.id)
    else:
        form = OwnerForm(organization=organization)

    return render(
        request,
        'owners/owner_form.html',
        {
            'organization': organization,
            'role': get_user_role_display(request.user, organization),
            'form': form,
            'is_edit': False,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def owner_edit(request, organization_id, owner_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    if not can_manage_owners(request.user, organization):
        raise PermissionDenied

    owner = get_object_or_404(Owner, pk=owner_id, organization=organization)
    old_values = _owner_snapshot(owner)
    previous_email = owner.primary_email

    if request.method == 'POST':
        form = OwnerForm(request.POST, instance=owner, organization=organization)
        if form.is_valid():
            new_is_active = form.cleaned_data['is_active']
            new_cat_flag = form.cleaned_data['is_category_level_owner']

            # Prevent removing active/eligible status from the sole company-level owner.
            is_company_owner = OrganizationOwner.objects.filter(
                organization=organization,
                owner=owner,
            ).exists()
            if is_company_owner and (not new_is_active or not new_cat_flag):
                other_active_company_owners = OrganizationOwner.objects.filter(
                    organization=organization,
                    owner__is_active=True,
                    owner__is_category_level_owner=True,
                ).exclude(owner=owner).count()
                if other_active_company_owners == 0:
                    form.add_error(
                        None,
                        'This owner is the sole active Company-level Owner. Assign another Company-level Owner before deactivating or removing eligibility.',
                    )

            if not form.errors:
                with transaction.atomic():
                    updated_owner = form.save()
                    sync_owner_updates_to_notifications(
                        updated_owner,
                        previous_email=previous_email,
                    )
                    AuditLog.record(
                        organization=organization,
                        user=request.user,
                        action='update',
                        model_name='Owner',
                        record_id=updated_owner.id,
                        old_values=old_values,
                        new_values=_owner_snapshot(updated_owner),
                        description=f'Updated owner "{updated_owner.name}" ({updated_owner.owner_ref}).',
                    )
                messages.success(request, 'Owner updated successfully.')
                return redirect('owners:owner_list', organization_id=organization.id)
    else:
        form = OwnerForm(instance=owner, organization=organization)

    return render(
        request,
        'owners/owner_form.html',
        {
            'organization': organization,
            'role': get_user_role_display(request.user, organization),
            'form': form,
            'owner': owner,
            'is_edit': True,
        },
    )


@login_required
@require_POST
def owner_toggle_status(request, organization_id, owner_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    if not can_manage_owners(request.user, organization):
        raise PermissionDenied

    owner = get_object_or_404(Owner, pk=owner_id, organization=organization)
    old_values = _owner_snapshot(owner)
    target_active = not owner.is_active

    if not target_active:
        is_company_owner = OrganizationOwner.objects.filter(
            organization=organization,
            owner=owner,
        ).exists()
        if is_company_owner:
            other_active = OrganizationOwner.objects.filter(
                organization=organization,
                owner__is_active=True,
                owner__is_category_level_owner=True,
            ).exclude(owner=owner).count()
            if other_active == 0:
                messages.error(
                    request,
                    'Cannot deactivate the sole active Company-level Owner.',
                )
                return redirect('owners:owner_list', organization_id=organization.id)

    with transaction.atomic():
        owner.is_active = target_active
        owner.save()
        sync_owner_updates_to_notifications(owner, previous_email=owner.primary_email)
        AuditLog.record(
            organization=organization,
            user=request.user,
            action='update',
            model_name='Owner',
            record_id=owner.id,
            old_values=old_values,
            new_values=_owner_snapshot(owner),
            description=(
                f'{"Activated" if owner.is_active else "Deactivated"} owner '
                f'"{owner.name}" ({owner.owner_ref}).'
            ),
        )

    messages.success(
        request,
        f'Owner "{owner.name}" {"activated" if owner.is_active else "deactivated"}.',
    )
    return redirect('owners:owner_list', organization_id=organization.id)


@login_required
@require_http_methods(["GET", "POST"])
def organization_owners(request, organization_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    if not can_manage_owner_types(request.user, organization):
        raise PermissionDenied

    current_owner_ids = list(
        OrganizationOwner.objects
        .filter(organization=organization)
        .values_list('owner_id', flat=True)
    )

    if request.method == 'POST':
        form = OrganizationOwnersForm(request.POST, organization=organization)
        if form.is_valid():
            selected_owners = form.cleaned_data['owners']
            try:
                with transaction.atomic():
                    sync_organization_owners(organization, selected_owners)
                    AuditLog.record(
                        organization=organization,
                        user=request.user,
                        action='update',
                        model_name='OrganizationOwner',
                        record_id=organization.id,
                        old_values={'owner_ids': sorted(current_owner_ids)},
                        new_values={'owner_ids': sorted(o.id for o in selected_owners)},
                        description='Updated company-level owners.',
                    )
                messages.success(request, 'Company-level owners updated successfully.')
                return redirect('owners:owner_list', organization_id=organization.id)
            except ValidationError as exc:
                form.add_error(None, exc)
    else:
        form = OrganizationOwnersForm(
            organization=organization,
            initial={'owners': current_owner_ids},
        )

    return render(
        request,
        'owners/organization_owners.html',
        {
            'organization': organization,
            'role': get_user_role_display(request.user, organization),
            'form': form,
        },
    )


@login_required
@require_http_methods(["GET"])
def owner_type_list(request, organization_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    if not can_manage_owner_types(request.user, organization):
        raise PermissionDenied

    owner_types = OwnerType.objects.filter(organization=organization).order_by('name')
    return render(
        request,
        'owners/owner_type_list.html',
        {
            'organization': organization,
            'role': get_user_role_display(request.user, organization),
            'owner_types': owner_types,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def owner_type_create(request, organization_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    if not can_manage_owner_types(request.user, organization):
        raise PermissionDenied

    if request.method == 'POST':
        form = OwnerTypeForm(request.POST, organization=organization)
        if form.is_valid():
            with transaction.atomic():
                owner_type = form.save(commit=False)
                owner_type.organization = organization
                owner_type.save()
                AuditLog.record(
                    organization=organization,
                    user=request.user,
                    action='create',
                    model_name='OwnerType',
                    record_id=owner_type.id,
                    new_values={'name': owner_type.name, 'is_active': owner_type.is_active},
                    description=f'Created owner type "{owner_type.name}".',
                )
            messages.success(request, f'Owner type "{owner_type.name}" created.')
            return redirect('owners:owner_type_list', organization_id=organization.id)
    else:
        form = OwnerTypeForm(organization=organization)

    return render(
        request,
        'owners/owner_type_form.html',
        {
            'organization': organization,
            'role': get_user_role_display(request.user, organization),
            'form': form,
            'is_edit': False,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def owner_type_edit(request, organization_id, type_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    if not can_manage_owner_types(request.user, organization):
        raise PermissionDenied

    owner_type = get_object_or_404(OwnerType, pk=type_id, organization=organization)
    old_values = {'name': owner_type.name, 'is_active': owner_type.is_active}

    if request.method == 'POST':
        form = OwnerTypeForm(request.POST, instance=owner_type, organization=organization)
        if form.is_valid():
            with transaction.atomic():
                updated = form.save()
                AuditLog.record(
                    organization=organization,
                    user=request.user,
                    action='update',
                    model_name='OwnerType',
                    record_id=updated.id,
                    old_values=old_values,
                    new_values={'name': updated.name, 'is_active': updated.is_active},
                    description=f'Updated owner type "{updated.name}".',
                )
            messages.success(request, f'Owner type "{updated.name}" updated.')
            return redirect('owners:owner_type_list', organization_id=organization.id)
    else:
        form = OwnerTypeForm(instance=owner_type, organization=organization)

    return render(
        request,
        'owners/owner_type_form.html',
        {
            'organization': organization,
            'role': get_user_role_display(request.user, organization),
            'form': form,
            'owner_type': owner_type,
            'is_edit': True,
        },
    )


@login_required
@require_POST
def owner_type_toggle_status(request, organization_id, type_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    if not can_manage_owner_types(request.user, organization):
        raise PermissionDenied

    owner_type = get_object_or_404(OwnerType, pk=type_id, organization=organization)
    old_values = {'name': owner_type.name, 'is_active': owner_type.is_active}
    with transaction.atomic():
        owner_type.is_active = not owner_type.is_active
        owner_type.save()
        AuditLog.record(
            organization=organization,
            user=request.user,
            action='update',
            model_name='OwnerType',
            record_id=owner_type.id,
            old_values=old_values,
            new_values={'name': owner_type.name, 'is_active': owner_type.is_active},
            description=(
                f'{"Activated" if owner_type.is_active else "Deactivated"} '
                f'owner type "{owner_type.name}".'
            ),
        )
    messages.success(
        request,
        f'Owner type "{owner_type.name}" {"activated" if owner_type.is_active else "deactivated"}.',
    )
    return redirect('owners:owner_type_list', organization_id=organization.id)


@login_required
@require_POST
def owner_type_delete(request, organization_id, type_id):
    organization = _get_accessible_org_or_404(request.user, organization_id)
    if not can_manage_owner_types(request.user, organization):
        raise PermissionDenied

    owner_type = get_object_or_404(OwnerType, pk=type_id, organization=organization)
    if owner_type.owners.exists():
        messages.error(
            request,
            'This owner type is referenced by existing owners and cannot be deleted. Deactivate it instead.',
        )
        return redirect('owners:owner_type_list', organization_id=organization.id)

    with transaction.atomic():
        AuditLog.record(
            organization=organization,
            user=request.user,
            action='delete',
            model_name='OwnerType',
            record_id=owner_type.id,
            old_values={'name': owner_type.name, 'is_active': owner_type.is_active},
            description=f'Deleted owner type "{owner_type.name}".',
        )
        owner_type.delete()

    messages.success(request, f'Owner type "{owner_type.name}" deleted.')
    return redirect('owners:owner_type_list', organization_id=organization.id)
