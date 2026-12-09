from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from organizations.models import Organization, OrganizationMembership
from .forms import CategoryForm
from .models import Category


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


@login_required
def category_list(request, organization_id):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    categories = Category.objects.filter(
        organization=organization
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