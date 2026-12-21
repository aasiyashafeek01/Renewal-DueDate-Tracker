
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render, get_object_or_404
from django.views.decorators.http import require_http_methods, require_POST

from accounts.decorators import application_superuser_required
from .forms import MembershipCategoryPermissionForm, OrganizationForm
from .models import (
    MembershipCategoryPermission,
    Organization,
    OrganizationMembership,
)
from .permissions import (
    get_user_role_display,
    is_company_admin as user_is_company_admin,
)
from tracker.models import AuditLog


@application_superuser_required
def organization_create(request):
    if request.method == 'POST':
        form = OrganizationForm(request.POST)

        if form.is_valid():
            organization = form.save(commit=False)
            organization.created_by = request.user
            organization.save()

            messages.success(
                request,
                f'Organization "{organization.name}" created successfully.'
            )

            return redirect('organizations:organization_create')
    else:
        form = OrganizationForm()

    return render(
        request,
        'organizations/organization_form.html',
        {
            'form': form,
            'role': 'Super User',
        }
    )


@application_superuser_required
def organization_update(request, pk):
    organization = get_object_or_404(Organization, pk=pk)

    if request.method == 'POST':
        form = OrganizationForm(request.POST, instance=organization)

        if form.is_valid():
            form.save()

            messages.success(
                request,
                f'Organization "{organization.name}" updated successfully.'
            )

            return redirect('organizations:organization_list')
    else:
        form = OrganizationForm(instance=organization)

    return render(
        request,
        'organizations/organization_form.html',
        {
            'form': form,
            'organization': organization,
            'role': 'Super User',
        }
    )


@application_superuser_required
def organization_list(request):
    organizations = Organization.objects.all().order_by('-created_at')

    return render(
        request,
        'organizations/organization_list.html',
        {
            'organizations': organizations,
            'role': 'Super User',
        }
    )


@application_superuser_required
@require_POST
def organization_toggle_status(request, pk):
    organization = get_object_or_404(Organization, pk=pk)

    organization.is_active = not organization.is_active
    organization.save(update_fields=['is_active'])

    if organization.is_active:
        messages.success(request, 'Organization activated successfully.')
    else:
        messages.success(request, 'Organization deactivated successfully.')

    return redirect('organizations:organization_list')


@login_required
@require_http_methods(["GET", "POST"])
def membership_category_permissions(request, organization_id, membership_id):
    organization = get_object_or_404(
        Organization,
        pk=organization_id,
        is_active=True,
    )
    if not user_is_company_admin(request.user, organization):
        raise PermissionDenied

    membership = get_object_or_404(
        OrganizationMembership.objects.select_related('user'),
        pk=membership_id,
        organization=organization,
    )

    if membership.role == 'company_admin':
        raise PermissionDenied(
            'Company Admin category access cannot be restricted.'
        )

    existing_cat_ids = list(
        membership.category_permissions.values_list('category_id', flat=True)
    )

    if request.method == 'POST':
        form = MembershipCategoryPermissionForm(
            request.POST,
            organization=organization,
        )
        if form.is_valid():
            new_has_all = form.cleaned_data['has_all_categories']
            selected_categories = list(form.cleaned_data['categories'])
            new_cat_ids = sorted(cat.id for cat in selected_categories)

            with transaction.atomic():
                old_has_all = membership.has_all_categories
                membership.has_all_categories = new_has_all
                membership.save(update_fields=['has_all_categories'])

                MembershipCategoryPermission.objects.filter(
                    membership=membership,
                ).delete()

                MembershipCategoryPermission.objects.bulk_create([
                    MembershipCategoryPermission(
                        membership=membership,
                        category=cat,
                        granted_by=request.user,
                    )
                    for cat in selected_categories
                ])

                AuditLog.record(
                    organization=organization,
                    user=request.user,
                    action='update',
                    model_name='MembershipCategoryPermission',
                    record_id=membership.id,
                    old_values={
                        'has_all_categories': old_has_all,
                        'category_ids': sorted(existing_cat_ids),
                    },
                    new_values={
                        'has_all_categories': new_has_all,
                        'category_ids': new_cat_ids,
                    },
                    description=(
                        f'Updated category permissions for '
                        f'"{membership.user.email or membership.user.user_id}".'
                    ),
                )

            messages.success(
                request,
                'Category permissions updated successfully.',
            )
            return redirect('accounts:org_user_list', organization_id=organization.id)
    else:
        form = MembershipCategoryPermissionForm(
            organization=organization,
            initial={
                'has_all_categories': membership.has_all_categories,
                'categories': existing_cat_ids,
            },
        )

    role = get_user_role_display(request.user, organization)
    return render(
        request,
        'organizations/membership_permissions.html',
        {
            'organization': organization,
            'role': role,
            'membership': membership,
            'form': form,
        },
    )
