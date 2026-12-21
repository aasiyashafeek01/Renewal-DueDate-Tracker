from django.shortcuts import get_object_or_404

from .models import (
    MembershipCategoryPermission,
    Organization,
    OrganizationMembership,
)


def get_accessible_organizations(user):
    if not user or not user.is_authenticated:
        return Organization.objects.none()
    if user.is_application_superuser:
        return Organization.objects.filter(is_active=True)

    return Organization.objects.filter(
        memberships__user=user,
        memberships__is_active=True,
        is_active=True,
    ).distinct()


def get_active_membership(user, organization):
    if not user or not user.is_authenticated or organization is None:
        return None
    return OrganizationMembership.objects.filter(
        user=user,
        organization=organization,
        is_active=True,
    ).first()


def get_user_role_display(user, organization):
    if user.is_application_superuser:
        return 'Super User'
    membership = get_object_or_404(
        OrganizationMembership,
        user=user,
        organization=organization,
        is_active=True,
    )
    return membership.get_role_display()


def is_company_admin(user, organization):
    if not user or not user.is_authenticated or organization is None:
        return False
    if user.is_application_superuser:
        return True
    return OrganizationMembership.objects.filter(
        user=user,
        organization=organization,
        role='company_admin',
        is_active=True,
    ).exists()


def can_edit_items(user, organization):
    if not user or not user.is_authenticated or organization is None:
        return False
    if user.is_application_superuser:
        return True
    return OrganizationMembership.objects.filter(
        user=user,
        organization=organization,
        role__in=['company_admin', 'regular_user'],
        is_active=True,
    ).exists()


def can_manage_owners(user, organization):
    return can_edit_items(user, organization)


def can_manage_owner_types(user, organization):
    return is_company_admin(user, organization)


def has_unrestricted_category_access(user, organization):
    if not user or not user.is_authenticated or organization is None:
        return False
    if user.is_application_superuser:
        return True
    membership = get_active_membership(user, organization)
    if not membership:
        return False
    return membership.role == 'company_admin' or membership.has_all_categories


def get_permitted_categories(user, organization, include_inactive=True):
    from tracker.models import Category

    base_qs = Category.objects.filter(organization=organization)
    if not include_inactive:
        base_qs = base_qs.filter(is_active=True)

    if not user or not user.is_authenticated or organization is None:
        return Category.objects.none()

    if user.is_application_superuser:
        return base_qs.order_by('name')

    membership = get_active_membership(user, organization)
    if not membership:
        return Category.objects.none()

    if membership.role == 'company_admin' or membership.has_all_categories:
        return base_qs.order_by('name')

    return base_qs.filter(
        membership_permissions__membership=membership,
    ).distinct().order_by('name')


def can_access_category(user, organization, category):
    if not user or not user.is_authenticated or organization is None or category is None:
        return False
    if category.organization_id != organization.id:
        return False
    if user.is_application_superuser:
        return True

    membership = get_active_membership(user, organization)
    if not membership:
        return False
    if membership.role == 'company_admin' or membership.has_all_categories:
        return True

    return MembershipCategoryPermission.objects.filter(
        membership=membership,
        category=category,
    ).exists()
