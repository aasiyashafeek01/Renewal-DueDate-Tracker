
from django import forms
from django.contrib.auth.forms import AuthenticationForm

from .models import User
from organizations.models import Organization, OrganizationMembership


class IdentifierLoginForm(AuthenticationForm):

    username = forms.CharField(
        label="Email / User ID / Mobile Number",
        max_length=254,
        widget=forms.TextInput(
            attrs={
                "autofocus": True,
                "autocomplete": "username",
                "placeholder": "Enter your email, user ID or mobile number",
            }
        ),
    )

    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "current-password",
                "placeholder": "Enter your password",
            }
        ),
    )


class ManagedUserCreationForm(forms.ModelForm):

    organization = forms.ModelChoiceField(
        queryset=Organization.objects.none(),
        label="Organization",
    )

    role = forms.ChoiceField(
        choices=[],
        label="User Role",
    )

    email = forms.EmailField(
        required=True,
        label="Email Address",
    )

    class Meta:
        model = User
        fields = [
            'first_name',
            'last_name',
            'email',
            'user_id',
            'mobile_number',
        ]

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)

        if actor.is_application_superuser:
            self.fields['organization'].queryset = (
                Organization.objects.filter(is_active=True)
            )

            self.fields['role'].choices = [
                ('company_admin', 'Company Admin'),
            ]

        else:
            managed_organizations = Organization.objects.filter(
                memberships__user=actor,
                memberships__role='company_admin',
                memberships__is_active=True,
                is_active=True,
            ).distinct()

            self.fields['organization'].queryset = managed_organizations

            self.fields['role'].choices = [
                ('regular_user', 'Regular User'),
                ('viewer', 'Viewer'),
            ]


class ExistingUserMembershipForm(forms.Form):

    email = forms.EmailField(
        label="Existing User's Email",
    )

    organization = forms.ModelChoiceField(
        queryset=Organization.objects.none(),
        label="Organization",
    )

    role = forms.ChoiceField(
        choices=[],
        label="User Role",
    )

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)

        if actor.is_application_superuser:
            self.fields['organization'].queryset = (
                Organization.objects.filter(is_active=True)
            )

            self.fields['role'].choices = [
                ('company_admin', 'Company Admin'),
            ]

        else:
            self.fields['organization'].queryset = (
                Organization.objects.filter(
                    memberships__user=actor,
                    memberships__role='company_admin',
                    memberships__is_active=True,
                    is_active=True,
                ).distinct()
            )

            self.fields['role'].choices = [
                ('regular_user', 'Regular User'),
                ('viewer', 'Viewer'),
            ]

    def clean(self):
        cleaned_data = super().clean()

        email = cleaned_data.get('email')
        organization = cleaned_data.get('organization')

        if email and organization:
            try:
                user = User.objects.get(
                    email__iexact=email,
                    is_active=True,
                )
            except User.DoesNotExist:
                raise forms.ValidationError(
                    "No active user account exists with this email."
                )
            except User.MultipleObjectsReturned:
                raise forms.ValidationError(
                    "Multiple accounts were found. Please contact support."
                )

            if OrganizationMembership.objects.filter(
                user=user,
                organization=organization,
            ).exists():
                raise forms.ValidationError(
                    "This user already belongs to the selected organization."
                )

            cleaned_data['existing_user'] = user

        return cleaned_data
