
import secrets
import uuid

from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.views import (
    LoginView,
    LogoutView,
    PasswordChangeView,
)
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required

from .forms import (
    IdentifierLoginForm,
    ManagedUserCreationForm,
    ManagedUserEditForm,
    ExistingUserLookupForm,
    ExistingUserMembershipForm,
)

from .models import User
from organizations.models import Organization, OrganizationMembership, MembershipCategoryPermission
from organizations.permissions import (
    get_user_role_display,
    is_company_admin as user_is_company_admin,
)
from tracker.models import AuditLog


class CustomLoginView(LoginView):
    template_name = 'accounts/login.html'
    form_class = IdentifierLoginForm

    def get_success_url(self):
        if self.request.user.must_change_password:
            return reverse('accounts:password_change')

        return super().get_success_url()


class CustomPasswordChangeView(PasswordChangeView):
    template_name = 'accounts/password_change.html'
    success_url = reverse_lazy('accounts:login')

    def form_valid(self, form):
        response = super().form_valid(form)

        self.request.user.must_change_password = False
        self.request.user.save(update_fields=['must_change_password'])

        update_session_auth_hash(self.request, self.request.user)

        return response


class CustomLogoutView(LogoutView):
    next_page = reverse_lazy('accounts:login')


def get_user_navigation_context(user):
    if user.is_application_superuser:
        organization = Organization.objects.filter(
            is_active=True
        ).order_by('name').first()
        role = 'Super User'
    else:
        membership = OrganizationMembership.objects.filter(
            user=user,
            role='company_admin',
            is_active=True,
            organization__is_active=True,
        ).select_related('organization').order_by(
            'organization__name'
        ).first()

        organization = membership.organization if membership else None
        role = membership.get_role_display() if membership else None

    return {
        'organization': organization,
        'role': role,
    }

@login_required
@require_http_methods(["GET", "POST"])
def user_create(request):

    actor = request.user

    # Only Super Users and active Company Admins can create accounts.
    is_company_admin = OrganizationMembership.objects.filter(
        user=actor,
        role='company_admin',
        is_active=True,
        organization__is_active=True,
    ).exists()

    if not actor.is_application_superuser and not is_company_admin:
        raise PermissionDenied

    if request.method == 'POST':
        form = ManagedUserCreationForm(
            request.POST,
            actor=actor,
        )

        if form.is_valid():
            try:
                with transaction.atomic():
                    user = form.save(commit=False)

                    # Generate an internal username because users log in
                    # using email, User ID or mobile number.
                    while True:
                        generated_username = uuid.uuid4().hex
                        if not User.objects.filter(
                            username=generated_username
                        ).exists():
                            break

                    user.username = generated_username
                    user.is_active = True
                    user.must_change_password = True

                    # Generate a temporary password.
                    temporary_password = secrets.token_urlsafe(16)
                    user.set_password(temporary_password)

                    # Validate all user fields before saving.
                    user.full_clean()
                    user.save()

                    # Assign the selected organization and role.
                    selected_org = form.cleaned_data['organization']
                    selected_role = form.cleaned_data['role']

                    membership = OrganizationMembership.objects.create(
                        user=user,
                        organization=selected_org,
                        role=selected_role,
                    )

                    # Configure category access for Regular Users and Viewers.
                    if not actor.is_application_superuser:
                        access_scope = form.cleaned_data['access_scope']
                        selected_categories = form.cleaned_data['categories']

                        membership.has_all_categories = (access_scope == 'all')
                        membership.save(update_fields=['has_all_categories'])

                        if access_scope == 'selected':
                            for category in selected_categories:
                                MembershipCategoryPermission.objects.create(
                                    membership=membership,
                                    category=category,
                                    granted_by=actor,
                                )

                    AuditLog.record(
                        organization=selected_org,
                        user=actor,
                        action='create',
                        model_name='User',
                        record_id=user.id,
                        new_values={
                            'email': user.email,
                            'user_id': user.user_id,
                            'mobile_number': user.mobile_number,
                            'whatsapp_number': user.whatsapp_number,
                            'role': selected_role,
                            'membership_id': membership.id,
                            'category_access': (
                                'all'
                                if membership.has_all_categories
                                else 'selected'
                            ),
                            'permitted_categories': (
                                list(
                                    membership.category_permissions.values_list(
                                        'category__name',
                                        flat=True,
                                    )
                                )
                                if not membership.has_all_categories
                                else ['All Categories']
                            ),
                        },
                        description=f'Created user account "{user.email}" ({selected_role}).',
                    )

                    # Send the temporary password to the new user.
                    send_mail(
                        subject='Your Renewal & DueDate Tracker account',
                        message=(
                            f'Hello {user.first_name or "User"},\n\n'
                            'Your account has been created.\n\n'
                            f'Login ID: {user.email}\n'
                            f'Temporary password: {temporary_password}\n\n'
                            'Please log in and change your password '
                            'when prompted.\n\n'
                            'Regards,\n'
                            'Renewal & DueDate Tracker'
                        ),
                        from_email=None,
                        recipient_list=[user.email],
                        fail_silently=False,
                    )

                messages.success(
                    request,
                    'User account created. The temporary password '
                    'has been emailed to the user.',
                )
                return redirect('accounts:user_create')

            except Exception:
                messages.error(
                    request,
                    'Could not create the user or send the email. '
                    'Please check the details and try again.',
                )

    else:
        form = ManagedUserCreationForm(
            actor=actor,
            initial={
                'organization': request.GET.get('organization')
            } if request.GET.get('organization') else None,
        )

    return render(
        request,
        'accounts/user_create.html',
        {
            'form': form,
            **get_user_navigation_context(actor),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def user_add_membership(request):
    actor = request.user

    is_company_admin = OrganizationMembership.objects.filter(
        user=actor,
        role='company_admin',
        is_active=True,
        organization__is_active=True,
    ).exists()

    if not actor.is_application_superuser and not is_company_admin:
        raise PermissionDenied

    matched_user = None
    lookup_form = ExistingUserLookupForm()
    membership_form = None

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'lookup':
            lookup_form = ExistingUserLookupForm(request.POST)

            if lookup_form.is_valid():
                matched_user = lookup_form.cleaned_data['existing_user']

                membership_form = ExistingUserMembershipForm(
                    initial={'user_id': matched_user.user_id},
                    actor=actor,
                )

        elif action == 'add':
            membership_form = ExistingUserMembershipForm(
                request.POST,
                actor=actor,
            )

            if membership_form.is_valid():
                user = membership_form.cleaned_data['existing_user']
                organization = membership_form.cleaned_data['organization']
                role = membership_form.cleaned_data['role']

                with transaction.atomic():
                    membership, _ = OrganizationMembership.objects.update_or_create(
                        user=user,
                        organization=organization,
                        defaults={
                            'role': role,
                            'is_active': True,
                        },
                    )

                    # Remove any old category permissions before
                    # applying the newly granted access.
                    membership.category_permissions.all().delete()

                    if role == 'company_admin':
                        membership.has_all_categories = True

                    else:
                        access_scope = membership_form.cleaned_data[
                            'access_scope'
                        ]

                        membership.has_all_categories = (
                            access_scope == 'all'
                        )

                        if access_scope == 'selected':
                            MembershipCategoryPermission.objects.bulk_create([
                                MembershipCategoryPermission(
                                    membership=membership,
                                    category=category,
                                    granted_by=actor,
                                )
                                for category in membership_form.cleaned_data[
                                    'categories'
                                ]
                            ])

                    membership.save(
                        update_fields=['has_all_categories']
                    )

                messages.success(
                    request,
                    'Existing user successfully added to the organization.',
                )
                return redirect('accounts:user_add_membership')

    else:
        # Restore the selected user and organization when the
        # organization dropdown triggers a page refresh.
        user_id = request.GET.get('user_id')
        organization_id = request.GET.get('organization')

        if user_id:
            matched_user = get_object_or_404(
                User,
                user_id__iexact=user_id,
                is_active=True,
            )

            membership_form = ExistingUserMembershipForm(
                initial={
                    'user_id': matched_user.user_id,
                    'organization': organization_id,
                },
                actor=actor,
            )

    return render(
        request,
        'accounts/user_add_membership.html',
        {
            'lookup_form': lookup_form,
            'membership_form': membership_form,
            'matched_user': matched_user,
            **get_user_navigation_context(actor),
        },
    )

@login_required
@require_http_methods(["GET"])
def org_user_list(request, organization_id):
    organization = get_object_or_404(
        Organization,
        pk=organization_id,
        is_active=True,
    )
    if not user_is_company_admin(request.user, organization):
        raise PermissionDenied

    query = request.GET.get('q', '').strip()
    memberships = (
        OrganizationMembership.objects
        .filter(organization=organization)
        .select_related('user')
        .prefetch_related('category_permissions__category')
        .order_by('user__first_name', 'user__last_name', 'user__email')
    )
    if query:
        memberships = memberships.filter(
            Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(user__email__icontains=query)
            | Q(user__user_id__icontains=query)
            | Q(user__mobile_number__icontains=query)
            | Q(user__whatsapp_number__icontains=query)
        )

    role = get_user_role_display(request.user, organization)
    return render(
        request,
        'accounts/user_list.html',
        {
            'organization': organization,
            'role': role,
            'memberships': memberships,
            'query': query,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def user_edit(request, organization_id, membership_id):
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
    target_user = membership.user

    if target_user.is_application_superuser and not request.user.is_application_superuser:
        raise PermissionDenied

    if request.method == 'POST':
        old_values = {
            'first_name': target_user.first_name,
            'last_name': target_user.last_name,
            'email': target_user.email,
            'user_id': target_user.user_id,
            'mobile_number': target_user.mobile_number,
            'whatsapp_number': target_user.whatsapp_number,
            'is_active': target_user.is_active,
        }
        form = ManagedUserEditForm(request.POST, instance=target_user)
        if form.is_valid():
            with transaction.atomic():
                updated_user = form.save()
                AuditLog.record(
                    organization=organization,
                    user=request.user,
                    action='update',
                    model_name='User',
                    record_id=updated_user.id,
                    old_values=old_values,
                    new_values={
                        'first_name': updated_user.first_name,
                        'last_name': updated_user.last_name,
                        'email': updated_user.email,
                        'user_id': updated_user.user_id,
                        'mobile_number': updated_user.mobile_number,
                        'whatsapp_number': updated_user.whatsapp_number,
                        'is_active': updated_user.is_active,
                    },
                    description=f'Updated user "{updated_user.email}".',
                )
            messages.success(request, 'User details updated successfully.')
            return redirect('accounts:org_user_list', organization_id=organization.id)
    else:
        form = ManagedUserEditForm(instance=target_user)

    role = get_user_role_display(request.user, organization)
    return render(
        request,
        'accounts/user_edit.html',
        {
            'organization': organization,
            'role': role,
            'membership': membership,
            'target_user': target_user,
            'form': form,
        },
    )
