
from django import forms
from django.contrib.auth.forms import AuthenticationForm

from .models import User
from .phone_utils import normalize_mobile_number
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


class _ManagedUserPhoneMixin:

    def clean_mobile_number(self):
        return normalize_mobile_number(self.cleaned_data.get('mobile_number'))

    def clean_whatsapp_number(self):
        return normalize_mobile_number(self.cleaned_data.get('whatsapp_number'))

    def clean(self):
        cleaned_data = super().clean()
        mobile = cleaned_data.get('mobile_number')
        whatsapp = cleaned_data.get('whatsapp_number')

        if not whatsapp and not self.errors.get('whatsapp_number'):
            if mobile:
                cleaned_data['whatsapp_number'] = mobile
                self.instance.whatsapp_number = mobile
            elif not self.errors.get('mobile_number'):
                self.add_error(
                    'whatsapp_number',
                    'WhatsApp number is required (or provide a mobile number to use as default).',
                )

        return cleaned_data


class ManagedUserCreationForm(_ManagedUserPhoneMixin, forms.ModelForm):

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

    whatsapp_number = forms.CharField(
        required=False,
        max_length=20,
        label="WhatsApp Number",
        help_text="Include country code (e.g. +919876543210). Leave blank to default to Mobile Number.",
    )

    class Meta:
        model = User
        fields = [
            'first_name',
            'last_name',
            'email',
            'user_id',
            'mobile_number',
            'whatsapp_number',
        ]

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['mobile_number'].help_text = (
            "Optional. Include country code (e.g. +919876543210)."
        )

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


class ManagedUserEditForm(_ManagedUserPhoneMixin, forms.ModelForm):

    email = forms.EmailField(
        required=True,
        label="Email Address",
    )

    whatsapp_number = forms.CharField(
        required=False,
        max_length=20,
        label="WhatsApp Number",
        help_text="Include country code (e.g. +919876543210). Leave blank to default to Mobile Number.",
    )

    class Meta:
        model = User
        fields = [
            'first_name',
            'last_name',
            'email',
            'user_id',
            'mobile_number',
            'whatsapp_number',
            'is_active',
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['mobile_number'].help_text = (
            "Optional. Include country code (e.g. +919876543210)."
        )



class ExistingUserLookupForm(forms.Form):
    user_id = forms.CharField(
        max_length=50,
        label="Existing User ID",
    )

    def clean_user_id(self):
        user_id = self.cleaned_data['user_id'].strip()

        try:
            user = User.objects.get(
                user_id__iexact=user_id,
                is_active=True,
            )
        except User.DoesNotExist:
            raise forms.ValidationError(
                "No active user account exists with this User ID."
            )

        self.cleaned_data['existing_user'] = user
        return user_id


class ExistingUserMembershipForm(forms.Form):
    user_id = forms.CharField(widget=forms.HiddenInput())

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

        user_id = cleaned_data.get('user_id')
        organization = cleaned_data.get('organization')

        if user_id and organization:
            try:
                user = User.objects.get(
                    user_id__iexact=user_id.strip(),
                    is_active=True,
                )
            except User.DoesNotExist:
                raise forms.ValidationError(
                    "The selected user account could not be found."
                )

            existing_membership = OrganizationMembership.objects.filter(
                user=user,
                organization=organization,
                is_active=True,
            ).exists()

            if existing_membership:
                raise forms.ValidationError(
                    "This user already has active access to this organization."
                )

            cleaned_data['existing_user'] = user

        return cleaned_data
