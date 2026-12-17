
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
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required

from .forms import (
    IdentifierLoginForm,
    ManagedUserCreationForm,
    ExistingUserLookupForm,
    ExistingUserMembershipForm,
)

from .models import User
from organizations.models import Organization, OrganizationMembership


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
                    OrganizationMembership.objects.create(
                        user=user,
                        organization=form.cleaned_data['organization'],
                        role=form.cleaned_data['role'],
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
        form = ManagedUserCreationForm(actor=actor)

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
        if request.POST.get('action') == 'lookup':
            lookup_form = ExistingUserLookupForm(request.POST)

            if lookup_form.is_valid():
                matched_user = lookup_form.cleaned_data['existing_user']

                membership_form = ExistingUserMembershipForm(
                    initial={'user_id': matched_user.user_id},
                    actor=actor,
                )

        elif request.POST.get('action') == 'add':
            membership_form = ExistingUserMembershipForm(
                request.POST,
                actor=actor,
            )

            if membership_form.is_valid():
                user = membership_form.cleaned_data['existing_user']
                organization = membership_form.cleaned_data['organization']

                with transaction.atomic():
                    OrganizationMembership.objects.update_or_create(
                        user=user,
                        organization=organization,
                        defaults={
                            'role': membership_form.cleaned_data['role'],
                            'is_active': True,
                        },
                    )

                messages.success(
                    request,
                    'Existing user successfully added to the organization.',
                )
                return redirect('accounts:user_add_membership')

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
