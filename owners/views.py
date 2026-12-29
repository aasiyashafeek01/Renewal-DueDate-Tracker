from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.urls import reverse, Resolver404
from django.views.decorators.http import require_http_methods, require_POST

from urllib.parse import urlsplit, urlencode

from organizations.models import (
    Organization,
    OrganizationMembership,
    MembershipCategoryPermission,
)
from organizations.permissions import (
    can_access_category,
    can_manage_owner_types,
    can_manage_owners,
    get_accessible_organizations,
    get_user_role_display,
    is_company_admin
)
from tracker.models import AuditLog, Category

from .forms import (
    CategoryOwnersForm,
    CategoryUserAccessForm,
    OrganizationOwnersForm,
    OwnerForm,
    OwnerTypeForm,
)
from .models import CategoryOwner, OrganizationOwner, Owner, OwnerType

from .services import (
    _ensure_contact_and_preference,
    add_category_owner,
    sync_organization_owners,
    sync_category_owners,
    sync_owner_updates_to_notifications,
)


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
        'alert_frequency': owner.alert_frequency,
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
    eligibility_filter = request.GET.get(
        'eligibility', 'all'
    ).strip()

    if status_filter not in ('active', 'inactive', 'all'):
        status_filter = 'active'

    if eligibility_filter not in ('all', 'eligible', 'document_only'):
        eligibility_filter = 'all'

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

    if eligibility_filter == 'eligible':
        owners = owners.filter(is_category_level_owner=True)
    elif eligibility_filter == 'document_only':
        owners = owners.filter(is_category_level_owner=False)

    if query:
        owners = owners.filter(
            Q(name__icontains=query)
            | Q(owner_ref__icontains=query)
            | Q(primary_email__icontains=query)
        )

    owners = owners.order_by('name', 'owner_ref')

    owner_types = OwnerType.objects.filter(
        organization=organization
    ).order_by('name')

    company_owners = (
        OrganizationOwner.objects
        .filter(organization=organization)
        .select_related('owner', 'owner__owner_type')
        .order_by('owner__name')
    )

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
            'eligibility_filter': eligibility_filter,
            'can_manage': can_manage_owners(
                request.user, organization
            ),
            'can_manage_types': can_manage_owner_types(
                request.user, organization
            ),
        },
    )



@login_required
@require_http_methods(["GET", "POST"])
def owner_create(request, organization_id):
    organization = _get_accessible_org_or_404(
        request.user, organization_id
    )

    if not can_manage_owners(request.user, organization):
        raise PermissionDenied

    category_mode = (
        request.GET.get('category_owner') == '1'
        or request.POST.get('category_owner') == '1'
    )

    company_mode = (
        request.GET.get('company_owner') == '1'
        or request.POST.get('company_owner') == '1'
    )

    if category_mode and company_mode:
        raise ValidationError(
            'Category and company owner modes cannot be used together.'
        )

    category = None

    if category_mode:
        category_id = (
            request.POST.get('category_id')
            or request.GET.get('category_id')
        )
        category = get_object_or_404(
            Category,
            pk=category_id,
            organization=organization,
        )
        if not can_access_category(request.user, organization, category):
            raise PermissionDenied

    next_url = request.POST.get('next') or request.GET.get('next', '')

    if next_url and not url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        next_url = ''

    if category_mode and not next_url:
        next_url = reverse(
            'owners:category_owners',
            args=[organization.id, category.id],
        )

    if company_mode and not next_url:
        next_url = reverse(
            'owners:organization_owners',
            args=[organization.id],
        )

    matching_owners = Owner.objects.none()
    existing_owners = Owner.objects.none()
    search_email = request.GET.get(
        'email',
        request.POST.get('email', ''),
    ).strip()

    if category_mode:
        existing_owners = (
            Owner.objects.filter(
                organization=organization,
                is_active=True,
                is_category_level_owner=True,
            )
            .exclude(category_assignments__category=category)
            .select_related('owner_type')
            .order_by('name')
        )

    elif company_mode:
        assigned_owner_ids = OrganizationOwner.objects.filter(
            organization=organization,
        ).values_list('owner_id', flat=True)

        existing_owners = (
            Owner.objects.filter(
                organization=organization,
                is_active=True,
                is_category_level_owner=True,
            )
            .exclude(id__in=assigned_owner_ids)
            .select_related('owner_type')
            .order_by('name')
        )

    if search_email and (category_mode or company_mode):
        matching_owners = existing_owners.filter(
            primary_email__iexact=search_email
        )

    if request.method == 'POST':
        action = request.POST.get('action', 'create')

        if (category_mode or company_mode) and action == 'assign':
            owner_id = request.POST.get('owner_id')

            owner = get_object_or_404(
                existing_owners,
                pk=owner_id,
            )

            try:
                with transaction.atomic():
                    if category_mode:
                        current_count = CategoryOwner.objects.filter(
                            category=category,
                            owner__is_active=True,
                        ).count()

                        if current_count >= CategoryOwner.MAX_OWNERS_PER_CATEGORY:
                            raise ValidationError(
                                'This category already has the maximum number of active owners.'
                            )

                        old_owner_ids = list(
                            CategoryOwner.objects.filter(
                                category=category,
                                owner__is_active=True,
                            ).values_list('owner_id', flat=True)
                        )

                        add_category_owner(category, owner)

                        new_owner_ids = sorted(
                            CategoryOwner.objects.filter(
                                category=category,
                                owner__is_active=True,
                            ).values_list('owner_id', flat=True)
                        )

                        AuditLog.record(
                            organization=organization,
                            user=request.user,
                            action='update',
                            model_name='CategoryOwner',
                            record_id=category.id,
                            old_values={
                                'owner_ids': sorted(old_owner_ids)
                            },
                            new_values={
                                'owner_ids': new_owner_ids
                            },
                            description=(
                                f'Assigned owner "{owner.name}" '
                                f'to category "{category.name}".'
                            ),
                        )

                    else:
                        assignment, created = (
                            OrganizationOwner.objects.get_or_create(
                                organization=organization,
                                owner=owner,
                            )
                        )

                        _ensure_contact_and_preference(
                            organization=organization,
                            level='organization',
                            owner=owner,
                        )

                        if created:
                            new_owner_ids = sorted(
                                OrganizationOwner.objects.filter(
                                    organization=organization,
                                ).values_list('owner_id', flat=True)
                            )

                            AuditLog.record(
                                organization=organization,
                                user=request.user,
                                action='update',
                                model_name='OrganizationOwner',
                                record_id=organization.id,
                                old_values={},
                                new_values={
                                    'owner_ids': new_owner_ids
                                },
                                description=(
                                    f'Assigned owner "{owner.name}" '
                                    'at company level.'
                                ),
                            )

                messages.success(
                    request,
                    (
                        f'{owner.name} was assigned to {category.name}.'
                        if category_mode
                        else f'{owner.name} was assigned at company level.'
                    ),
                )
                return redirect(next_url)

            except ValidationError as exc:
                messages.error(request, '; '.join(exc.messages))

        else:
            form = OwnerForm(
                request.POST,
                organization=organization,
            )

            if category_mode or company_mode:
                form.fields.pop('is_active', None)
                form.fields.pop('is_category_level_owner', None)

            if form.is_valid():
                try:
                    with transaction.atomic():
                        if category_mode:
                            current_count = CategoryOwner.objects.filter(
                                category=category,
                                owner__is_active=True,
                            ).count()

                            if current_count >= CategoryOwner.MAX_OWNERS_PER_CATEGORY:
                                raise ValidationError(
                                    'This category already has the maximum number of active owners.'
                                )

                        owner = form.save(commit=False)
                        owner.organization = organization

                        if category_mode or company_mode:
                            owner.is_active = True
                            owner.is_category_level_owner = True

                        owner.save()

                        AuditLog.record(
                            organization=organization,
                            user=request.user,
                            action='create',
                            model_name='Owner',
                            record_id=owner.id,
                            new_values=_owner_snapshot(owner),
                            description=(
                                f'Created owner "{owner.name}" '
                                f'({owner.owner_ref}).'
                            ),
                        )

                        if category_mode:
                            add_category_owner(category, owner)

                            new_owner_ids = sorted(
                                CategoryOwner.objects.filter(
                                    category=category,
                                    owner__is_active=True,
                                ).values_list('owner_id', flat=True)
                            )

                            AuditLog.record(
                                organization=organization,
                                user=request.user,
                                action='update',
                                model_name='CategoryOwner',
                                record_id=category.id,
                                old_values={},
                                new_values={
                                    'owner_ids': new_owner_ids
                                },
                                description=(
                                    f'Assigned newly created owner "{owner.name}" '
                                    f'to category "{category.name}".'
                                ),
                            )

                        elif company_mode:
                            OrganizationOwner.objects.create(
                                organization=organization,
                                owner=owner,
                            )

                            _ensure_contact_and_preference(
                                organization=organization,
                                level='organization',
                                owner=owner,
                            )

                            AuditLog.record(
                                organization=organization,
                                user=request.user,
                                action='update',
                                model_name='OrganizationOwner',
                                record_id=organization.id,
                                old_values={},
                                new_values={
                                    'owner_ids': [owner.id]
                                },
                                description=(
                                    f'Assigned newly created owner "{owner.name}" '
                                    'at company level.'
                                ),
                            )

                    messages.success(
                        request,
                        (
                            f'{owner.name} was created and assigned to '
                            f'{category.name}.'
                            if category_mode
                            else (
                                f'{owner.name} was created and assigned '
                                'at company level.'
                                if company_mode
                                else f'Owner "{owner.name}" created successfully.'
                            )
                        ),
                    )

                    if category_mode or company_mode:
                        return redirect(next_url)

                    return redirect(
                        'owners:owner_list',
                        organization_id=organization.id,
                    )

                except ValidationError as exc:
                    form.add_error(None, exc)

    else:
        form = OwnerForm(organization=organization)

        if category_mode or company_mode:
            form.fields.pop('is_active', None)
            form.fields.pop('is_category_level_owner', None)

    return render(
        request,
        'owners/owner_form.html',
        {
            'organization': organization,
            'role': get_user_role_display(request.user, organization),
            'form': form,
            'is_edit': False,
            'next_url': next_url,
            'category': category,
            'category_mode': category_mode,
            'company_mode': company_mode,
            'matching_owners': matching_owners,
            'search_email': search_email,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def owner_edit(request, organization_id, owner_id):
    organization = _get_accessible_org_or_404(
        request.user,
        organization_id,
    )

    if not can_manage_owners(request.user, organization):
        raise PermissionDenied

    owner = get_object_or_404(
        Owner,
        pk=owner_id,
        organization=organization,
    )

    old_values = _owner_snapshot(owner)
    previous_email = owner.primary_email

    raw_next_url = request.POST.get("next") or request.GET.get("next")

    default_next_url = reverse(
        "owners:owner_list",
        kwargs={"organization_id": organization.id},
    )

    next_url = default_next_url
    return_context = "owner_list"

    if raw_next_url and url_has_allowed_host_and_scheme(
        raw_next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        from urllib.parse import urlsplit
        from django.urls import resolve, Resolver404

        try:
            resolved = resolve(urlsplit(raw_next_url).path)

            if (
                resolved.view_name == "owners:category_owners"
                and str(
                    resolved.kwargs.get("organization_id")
                ) == str(organization.id)
            ):
                category = get_object_or_404(
                    Category,
                    pk=resolved.kwargs.get("category_id"),
                    organization=organization,
                )

                next_url = reverse(
                    "owners:category_owners",
                    kwargs={
                        "organization_id": organization.id,
                        "category_id": category.id,
                    },
                )
                return_context = "category_owners"

            elif (
                resolved.view_name == "owners:organization_owners"
                and str(
                    resolved.kwargs.get("organization_id")
                ) == str(organization.id)
            ):
                next_url = reverse(
                    "owners:organization_owners",
                    kwargs={"organization_id": organization.id},
                )
                return_context = "organization_owners"

            elif (
                resolved.view_name == "owners:owner_list"
                and str(
                    resolved.kwargs.get("organization_id")
                ) == str(organization.id)
            ):
                next_url = default_next_url
                return_context = "owner_list"

        except Resolver404:
            pass

    if request.method == "POST":
        form = OwnerForm(
            request.POST,
            instance=owner,
            organization=organization,
        )

        if form.is_valid():
            new_is_active = form.cleaned_data["is_active"]
            new_cat_flag = form.cleaned_data[
                "is_category_level_owner"
            ]

            is_company_owner = OrganizationOwner.objects.filter(
                organization=organization,
                owner=owner,
            ).exists()

            if is_company_owner and (
                not new_is_active or not new_cat_flag
            ):
                other_active_company_owners = (
                    OrganizationOwner.objects.filter(
                        organization=organization,
                        owner__is_active=True,
                        owner__is_category_level_owner=True,
                    )
                    .exclude(owner=owner)
                    .count()
                )

                if other_active_company_owners == 0:
                    form.add_error(
                        None,
                        (
                            "This owner is the sole active "
                            "Company-level Owner. Assign another "
                            "Company-level Owner before deactivating "
                            "or removing eligibility."
                        ),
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
                        action="update",
                        model_name="Owner",
                        record_id=updated_owner.id,
                        old_values=old_values,
                        new_values=_owner_snapshot(updated_owner),
                        description=(
                            f'Updated owner "{updated_owner.name}" '
                            f"({updated_owner.owner_ref})."
                        ),
                    )

                messages.success(
                    request,
                    "Owner updated successfully.",
                )
                return redirect(next_url)

    else:
        form = OwnerForm(
            instance=owner,
            organization=organization,
        )

    return render(
        request,
        "owners/owner_form.html",
        {
            "organization": organization,
            "role": get_user_role_display(
                request.user,
                organization,
            ),
            "form": form,
            "owner": owner,
            "is_edit": True,
            "next_url": next_url,
            "return_context": return_context,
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
@require_http_methods(["GET"])
def category_owners(request, organization_id, category_id):
    organization = _get_accessible_org_or_404(
        request.user, organization_id
    )

    if not can_manage_owners(request.user, organization):
        raise PermissionDenied

    category = get_object_or_404(
        Category,
        pk=category_id,
        organization=organization,
    )
    if not can_access_category(request.user, organization, category):
        raise PermissionDenied

    assigned_owners = (
        CategoryOwner.objects
        .filter(category=category)
        .select_related('owner', 'owner__owner_type')
        .order_by('owner__name')
    )

    active_owner_count = assigned_owners.filter(
        owner__is_active=True
    ).count()

    return render(
        request,
        'owners/category_owners.html',
        {
            'organization': organization,
            'category': category,
            'role': get_user_role_display(request.user, organization),
            'assigned_owners': assigned_owners,
            'active_owner_count': active_owner_count,
        },
    )


from urllib.parse import urlsplit

from django.urls import resolve, reverse, Resolver404
from django.utils.http import url_has_allowed_host_and_scheme


@login_required
@require_http_methods(["GET"])
def organization_owners(request, organization_id):
    organization = _get_accessible_org_or_404(
        request.user,
        organization_id,
    )

    if not can_manage_owners(request.user, organization):
        raise PermissionDenied

    default_next_url = reverse(
        "notifications:notification_settings",
        kwargs={"organization_id": organization.id},
    )

    next_url = default_next_url
    raw_next_url = request.GET.get("next")

    if raw_next_url and url_has_allowed_host_and_scheme(
        raw_next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        try:
            resolved = resolve(urlsplit(raw_next_url).path)

            if (
                resolved.view_name == "notifications:notification_settings"
                and str(
                    resolved.kwargs.get("organization_id")
                ) == str(organization.id)
            ):
                next_url = raw_next_url

        except Resolver404:
            pass

    company_owner_assignments = (
        OrganizationOwner.objects
        .filter(organization=organization)
        .select_related("owner", "owner__owner_type")
        .order_by("owner__name")
    )

    return render(
        request,
        "owners/organization_owners.html",
        {
            "organization": organization,
            "role": get_user_role_display(
                request.user,
                organization,
            ),
            "company_owner_assignments": company_owner_assignments,
            "next_url": next_url,
        },
    )


@login_required
@require_POST
def remove_organization_owner(request, organization_id, owner_id):
    organization = _get_accessible_org_or_404(
        request.user,
        organization_id,
    )

    if not can_manage_owners(request.user, organization):
        raise PermissionDenied

    assignment = get_object_or_404(
        OrganizationOwner.objects.select_related("owner"),
        organization=organization,
        owner_id=owner_id,
    )

    owner = assignment.owner

    if owner.is_active:
        other_active_owners = (
            OrganizationOwner.objects
            .filter(
                organization=organization,
                owner__is_active=True,
            )
            .exclude(owner_id=owner.id)
            .count()
        )

        if other_active_owners == 0:
            messages.error(
                request,
                (
                    "You cannot remove the last active Company-level "
                    "Owner. Assign another active Owner first."
                ),
            )
            return redirect(
                reverse(
                    "owners:organization_owners",
                    kwargs={"organization_id": organization.id},
                )
            )

    with transaction.atomic():
        AuditLog.record(
            organization=organization,
            user=request.user,
            action="delete",
            model_name="OrganizationOwner",
            record_id=assignment.id,
            old_values={
                "owner_id": owner.id,
                "owner_name": owner.name,
                "owner_ref": owner.owner_ref,
            },
            new_values={},
            description=(
                f'Removed "{owner.name}" from Company-level Owners.'
            ),
        )

        assignment.delete()

    messages.success(
        request,
        f'"{owner.name}" was removed from Company-level Owners.',
    )

    raw_next_url = request.POST.get("next", "")
    next_url = reverse(
        "notifications:notification_settings",
        kwargs={"organization_id": organization.id},
    )

    if raw_next_url and url_has_allowed_host_and_scheme(
        raw_next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        try:
            resolved = resolve(urlsplit(raw_next_url).path)

            if (
                resolved.view_name == "owners:organization_owners"
                and str(
                    resolved.kwargs.get("organization_id")
                ) == str(organization.id)
            ):
                next_url = raw_next_url

        except Resolver404:
            pass

    return redirect(next_url)


@login_required
@require_http_methods(["GET"])
def category_manage(request, organization_id, category_id):
    organization = _get_accessible_org_or_404(
        request.user, organization_id
    )

    if not is_company_admin(request.user, organization):
        raise PermissionDenied

    category = get_object_or_404(
        Category,
        pk=category_id,
        organization=organization,
    )
    if not can_access_category(request.user, organization, category):
        raise PermissionDenied

    # Determine where the Back link should return.
    raw_next_url = request.GET.get('next')

    default_next_url = reverse(
        'tracker:category_list',
        kwargs={'organization_id': organization.id},
    )

    back_url = default_next_url

    if raw_next_url and url_has_allowed_host_and_scheme(
        raw_next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        from urllib.parse import urlsplit
        from django.urls import resolve, Resolver404

        try:
            resolved = resolve(urlsplit(raw_next_url).path)

            if (
                resolved.view_name == 'tracker:category_list'
                and str(
                    resolved.kwargs.get('organization_id')
                ) == str(organization.id)
            ):
                back_url = default_next_url

            elif (
                resolved.view_name == 'notifications:notification_settings'
                and str(
                    resolved.kwargs.get('organization_id')
                ) == str(organization.id)
            ):
                back_url = reverse(
                    'notifications:notification_settings',
                    kwargs={'organization_id': organization.id},
                )

        except Resolver404:
            pass

    # 1. Currently assigned category owners.
    assigned_owners = (
        CategoryOwner.objects
        .filter(category=category)
        .select_related('owner', 'owner__owner_type')
    )

    active_owner_count = assigned_owners.filter(
        owner__is_active=True
    ).count()

    # 2. Eligible existing owners, only if there is room.
    available_owners = Owner.objects.none()

    if active_owner_count < CategoryOwner.MAX_OWNERS_PER_CATEGORY:
        available_owners = (
            Owner.objects
            .filter(
                organization=organization,
                is_active=True,
                is_category_level_owner=True,
            )
            .exclude(category_assignments__category=category)
            .select_related('owner_type')
            .order_by('name')
        )

    # 3. All active categories.
    all_active_categories = list(
        Category.objects
        .filter(
            organization=organization,
            is_active=True,
        )
        .order_by('name')
    )

    # 4. Users who currently have access to this category.
    users_with_access = list(
        OrganizationMembership.objects
        .filter(
            organization=organization,
            is_active=True,
            role__in=['regular_user', 'viewer'],
        )
        .filter(
            Q(has_all_categories=True)
            | Q(category_permissions__category=category)
        )
        .select_related('user')
        .prefetch_related('category_permissions__category')
        .distinct()
        .order_by('user__email')
    )

    # 5. Attach each user's complete accessible category list.
    for membership in users_with_access:
        if membership.has_all_categories:
            membership.accessible_categories = all_active_categories
            membership.access_type_label = 'All Categories'
        else:
            membership.accessible_categories = [
                permission.category
                for permission in membership.category_permissions.all()
                if permission.category.is_active
            ]
            membership.access_type_label = 'Selected Categories'

    return render(
        request,
        'owners/category_manage.html',
        {
            'organization': organization,
            'category': category,
            'assigned_owners': assigned_owners,
            'active_owner_count': active_owner_count,
            'available_owners': available_owners,
            'users_with_access': users_with_access,
            'back_url': back_url,
            'role': get_user_role_display(
                request.user,
                organization,
            ),
        },
    )

@login_required
@require_http_methods(["GET", "POST"])
def category_manage_owners(request, organization_id, category_id):
    organization = _get_accessible_org_or_404(
        request.user, organization_id
    )

    if not is_company_admin(request.user, organization):
        raise PermissionDenied

    category = get_object_or_404(
        Category,
        pk=category_id,
        organization=organization,
    )
    if not can_access_category(request.user, organization, category):
        raise PermissionDenied

    active_owner_count = CategoryOwner.objects.filter(
        category=category,
        owner__is_active=True,
    ).count()

    if active_owner_count >= CategoryOwner.MAX_OWNERS_PER_CATEGORY:
        messages.error(
            request,
            'This category already has the maximum of 3 active owners.',
        )
        return redirect(
            'owners:category_manage',
            organization_id=organization.id,
            category_id=category.id,
        )

    # Eligible existing owners who are not already assigned.
    existing_owners = (
        Owner.objects
        .filter(
            organization=organization,
            is_active=True,
            is_category_level_owner=True,
        )
        .exclude(category_assignments__category=category)
        .select_related('owner_type')
        .order_by('name')
    )

    matching_owners = Owner.objects.none()

    # Prepare the Owner creation form.
    owner_form = OwnerForm(organization=organization)

    # These values are set automatically for this workflow.
    owner_form.fields.pop('is_active', None)
    owner_form.fields.pop('is_category_level_owner', None)

    if request.method == 'GET':
        email = request.GET.get('email', '').strip()

        if email:
            matching_owners = existing_owners.filter(
                primary_email__iexact=email
            )

            if not matching_owners.exists():
                # Check whether an Owner with this email already exists
                # but is assigned to this category or is ineligible.
                existing_email_owner = Owner.objects.filter(
                    organization=organization,
                    primary_email__iexact=email,
                ).first()

                if existing_email_owner:
                    if CategoryOwner.objects.filter(
                        category=category,
                        owner=existing_email_owner,
                    ).exists():
                        messages.info(
                            request,
                            'This Owner is already assigned to this category.',
                        )
                    else:
                        messages.info(
                            request,
                            'An Owner with this email exists, but is inactive '
                            'or is not eligible for category-level ownership.',
                        )
                else:
                    messages.info(
                        request,
                        'No existing Owner was found. You can create a new Owner below.',
                    )

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'assign':
            owner_id = request.POST.get('owner_id')

            owner = get_object_or_404(
                existing_owners,
                pk=owner_id,
            )

            try:
                with transaction.atomic():
                    # Recheck the limit while processing the assignment.
                    current_count = CategoryOwner.objects.filter(
                        category=category,
                        owner__is_active=True,
                    ).count()

                    if current_count >= CategoryOwner.MAX_OWNERS_PER_CATEGORY:
                        raise ValidationError(
                            'This category already has the maximum of 3 active owners.'
                        )

                    old_owner_ids = list(
                        CategoryOwner.objects.filter(
                            category=category,
                            owner__is_active=True,
                        ).values_list('owner_id', flat=True)
                    )

                    add_category_owner(category, owner)

                    new_owner_ids = sorted(
                        CategoryOwner.objects.filter(
                            category=category,
                            owner__is_active=True,
                        ).values_list('owner_id', flat=True)
                    )

                    AuditLog.record(
                        organization=organization,
                        user=request.user,
                        action='update',
                        model_name='CategoryOwner',
                        record_id=category.id,
                        old_values={
                            'owner_ids': sorted(old_owner_ids),
                        },
                        new_values={
                            'owner_ids': new_owner_ids,
                        },
                        description=(
                            f'Added owner "{owner.name}" to '
                            f'category "{category.name}".'
                        ),
                    )

                messages.success(
                    request,
                    f'{owner.name} was assigned to {category.name}.',
                )

                return redirect(
                    'owners:category_manage',
                    organization_id=organization.id,
                    category_id=category.id,
                )

            except ValidationError as exc:
                messages.error(request, '; '.join(exc.messages))

        elif action == 'create':
            owner_form = OwnerForm(
                request.POST,
                organization=organization,
            )

            owner_form.fields.pop('is_active', None)
            owner_form.fields.pop('is_category_level_owner', None)

            if owner_form.is_valid():
                try:
                    with transaction.atomic():
                        current_count = CategoryOwner.objects.filter(
                            category=category,
                            owner__is_active=True,
                        ).count()

                        if current_count >= CategoryOwner.MAX_OWNERS_PER_CATEGORY:
                            raise ValidationError(
                                'This category already has the maximum of 3 active owners.'
                            )

                        old_owner_ids = list(
                            CategoryOwner.objects.filter(
                                category=category,
                                owner__is_active=True,
                            ).values_list('owner_id', flat=True)
                        )

                        # Create an Owner record, not an application User.
                        owner = owner_form.save(commit=False)
                        owner.organization = organization
                        owner.is_active = True
                        owner.is_category_level_owner = True
                        owner.save()

                        AuditLog.record(
                            organization=organization,
                            user=request.user,
                            action='create',
                            model_name='Owner',
                            record_id=owner.id,
                            new_values=_owner_snapshot(owner),
                            description=(
                                f'Created owner "{owner.name}" '
                                f'({owner.owner_ref}) from category management.'
                            ),
                        )

                        # Assign the newly created Owner.
                        add_category_owner(category, owner)

                        new_owner_ids = sorted(
                            CategoryOwner.objects.filter(
                                category=category,
                                owner__is_active=True,
                            ).values_list('owner_id', flat=True)
                        )

                        AuditLog.record(
                            organization=organization,
                            user=request.user,
                            action='update',
                            model_name='CategoryOwner',
                            record_id=category.id,
                            old_values={
                                'owner_ids': sorted(old_owner_ids),
                            },
                            new_values={
                                'owner_ids': new_owner_ids,
                            },
                            description=(
                                f'Added newly created owner "{owner.name}" '
                                f'to category "{category.name}".'
                            ),
                        )

                    messages.success(
                        request,
                        f'{owner.name} was created and assigned successfully.',
                    )

                    return redirect(
                        'owners:category_manage',
                        organization_id=organization.id,
                        category_id=category.id,
                    )

                except ValidationError as exc:
                    messages.error(request, '; '.join(exc.messages))

        else:
            messages.error(request, 'Invalid action.')

    return render(
        request,
        'owners/category_add_owner.html',
        {
            'organization': organization,
            'category': category,
            'existing_owners': existing_owners,
            'matching_owners': matching_owners,
            'owner_form': owner_form,
            'search_email': request.GET.get('email', ''),
        },
    )

@login_required
@require_POST
def category_remove_owner(request, organization_id, category_id, owner_id):
    organization = _get_accessible_org_or_404(
        request.user, organization_id
    )

    if not is_company_admin(request.user, organization):
        raise PermissionDenied

    category = get_object_or_404(
        Category,
        pk=category_id,
        organization=organization,
    )
    if not can_access_category(request.user, organization, category):
        raise PermissionDenied

    assignment = get_object_or_404(
        CategoryOwner.objects.select_related('owner'),
        category=category,
        owner_id=owner_id,
    )

    owner = assignment.owner

    with transaction.atomic():
        old_owner_ids = sorted(
            CategoryOwner.objects.filter(
                category=category,
                owner__is_active=True,
            ).values_list('owner_id', flat=True)
        )

        email = (owner.primary_email or '').strip().lower()

        assignment.delete()

        if email:
            # Only deactivate the contact if no other active Owner
            # with this email remains assigned to this category.
            another_owner_uses_email = CategoryOwner.objects.filter(
                category=category,
                owner__is_active=True,
                owner__primary_email__iexact=email,
            ).exists()

            if not another_owner_uses_email:
                from notifications.models import NotificationContact

                NotificationContact.objects.filter(
                    organization=organization,
                    level='category',
                    category=category,
                    email__iexact=email,
                ).update(is_active=False)

        new_owner_ids = sorted(
            CategoryOwner.objects.filter(
                category=category,
                owner__is_active=True,
            ).values_list('owner_id', flat=True)
        )

        AuditLog.record(
            organization=organization,
            user=request.user,
            action='update',
            model_name='CategoryOwner',
            record_id=category.id,
            old_values={
                'owner_ids': old_owner_ids,
            },
            new_values={
                'owner_ids': new_owner_ids,
            },
            description=(
                f'Removed owner "{owner.name}" from '
                f'category "{category.name}".'
            ),
        )

    messages.success(
        request,
        'Category owner removed successfully.',
    )

    return redirect(
        'owners:category_manage',
        organization_id=organization.id,
        category_id=category.id,
    )


@login_required
@require_POST
def category_manage_access(request, organization_id, category_id):
    organization = _get_accessible_org_or_404(
        request.user, organization_id
    )

    if not is_company_admin(request.user, organization):
        raise PermissionDenied

    category = get_object_or_404(
        Category,
        pk=category_id,
        organization=organization,
    )
    if not can_access_category(request.user, organization, category):
        raise PermissionDenied

    form = CategoryUserAccessForm(request.POST, category=category)

    if not form.is_valid():
        messages.error(request, form.errors.as_text())
        return redirect(
            'owners:category_manage',
            organization_id=organization.id,
            category_id=category.id,
        )

    identifier = form.cleaned_data['identifier']
    User = get_user_model()

    user_lookup = Q(user__email__iexact=identifier)

    # Also support the configured login field, if it isn't email.
    if User.USERNAME_FIELD != 'email':
        user_lookup |= Q(**{
            f'user__{User.USERNAME_FIELD}__iexact': identifier
        })

    # A numeric identifier can also be the database User ID.
    if identifier.isdigit():
        user_lookup |= Q(user_id=int(identifier))

    membership = (
        OrganizationMembership.objects
        .select_related('user')
        .filter(
            user_lookup,
            organization=organization,
            is_active=True,
            role__in=['regular_user', 'viewer'],
        )
        .first()
    )

    if membership is None:
        messages.error(
            request,
            'No active Regular User or Viewer with that identifier '
            'was found in this organization.',
        )
        return redirect(
            'owners:category_manage',
            organization_id=organization.id,
            category_id=category.id,
        )

    try:
        with transaction.atomic():
            membership = (
                OrganizationMembership.objects
                .select_for_update()
                .get(pk=membership.pk)
            )

            if membership.has_all_categories:
                messages.info(
                    request,
                    'This user already has access to all categories.',
                )

            else:
                permission, created = (
                    MembershipCategoryPermission.objects.get_or_create(
                        membership=membership,
                        category=category,
                        defaults={'granted_by': request.user},
                    )
                )

                if created:
                    AuditLog.record(
                        organization=organization,
                        user=request.user,
                        action='create',
                        model_name='MembershipCategoryPermission',
                        record_id=permission.id,
                        old_values={},
                        new_values={
                            'membership_id': membership.id,
                            'category_id': category.id,
                        },
                        description=(
                            f'Granted {membership.user.email} access to '
                            f'category "{category.name}".'
                        ),
                    )

                    messages.success(
                        request,
                        f'Access granted to {membership.user.email}.',
                    )
                else:
                    messages.info(
                        request,
                        'This user already has access to this category.',
                    )

    except OrganizationMembership.DoesNotExist:
        messages.error(request, 'The user membership could not be found.')

    return redirect(
        'owners:category_manage',
        organization_id=organization.id,
        category_id=category.id,
    )

@login_required
@require_POST
def category_remove_user_access(
    request, organization_id, category_id, membership_id
):
    """Remove access to this category only."""
    organization = _get_accessible_org_or_404(
        request.user, organization_id
    )

    if not is_company_admin(request.user, organization):
        raise PermissionDenied

    category = get_object_or_404(
        Category,
        pk=category_id,
        organization=organization,
    )
    if not can_access_category(request.user, organization, category):
        raise PermissionDenied

    try:
        with transaction.atomic():
            membership = get_object_or_404(
                OrganizationMembership.objects.select_for_update(),
                pk=membership_id,
                organization=organization,
                is_active=True,
                role__in=['regular_user', 'viewer'],
            )

            old_has_all_categories = membership.has_all_categories

            old_category_ids = sorted(
                Category.objects.filter(
                    organization=organization,
                    is_active=True,
                ).values_list('id', flat=True)
            ) if old_has_all_categories else sorted(
                MembershipCategoryPermission.objects.filter(
                    membership=membership,
                    category__is_active=True,
                ).values_list('category_id', flat=True)
            )

            if membership.has_all_categories:
                other_categories = list(
                    Category.objects.filter(
                        organization=organization,
                        is_active=True,
                    ).exclude(pk=category.id)
                )

                if not other_categories:
                    raise ValidationError(
                        'This user cannot lose access because this is '
                        'the only active category in the organization.'
                    )

                # Convert All Categories access to Selected Categories.
                # Preserve access to every other active category.
                MembershipCategoryPermission.objects.bulk_create(
                    [
                        MembershipCategoryPermission(
                            membership=membership,
                            category=other_category,
                            granted_by=request.user,
                        )
                        for other_category in other_categories
                    ],
                    ignore_conflicts=True,
                )

                MembershipCategoryPermission.objects.filter(
                    membership=membership,
                    category=category,
                ).delete()

                membership.has_all_categories = False
                membership.save(update_fields=['has_all_categories'])

            else:
                # Remove only this category's permission.
                MembershipCategoryPermission.objects.filter(
                    membership=membership,
                    category=category,
                ).delete()

            new_category_ids = sorted(
                MembershipCategoryPermission.objects.filter(
                    membership=membership,
                    category__is_active=True,
                ).values_list('category_id', flat=True)
            )

            AuditLog.record(
                organization=organization,
                user=request.user,
                action='update',
                model_name='OrganizationMembership',
                record_id=membership.id,
                old_values={
                    'has_all_categories': old_has_all_categories,
                    'category_ids': old_category_ids,
                },
                new_values={
                    'has_all_categories': membership.has_all_categories,
                    'category_ids': new_category_ids,
                },
                description=(
                    f'Removed access to category "{category.name}" '
                    f'for {membership.user.email}.'
                ),
            )

        messages.success(
            request,
            f'Access to "{category.name}" removed successfully.',
        )

    except ValidationError as exc:
        messages.error(request, str(exc))

    return redirect(
        'owners:category_owners',
        organization_id=organization.id,
        category_id=category.id,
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
