import phonenumbers
from django import forms
from django.contrib.auth.forms import AuthenticationForm

from .models import User
from .phone_utils import normalize_mobile_number
from organizations.models import Organization, OrganizationMembership
from tracker.models import Category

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
    COUNTRY_CODES = sorted({
        (f'+{code}', f'+{code}')
        for code in phonenumbers.COUNTRY_CODE_TO_REGION_CODE
    })

    def _add_phone_fields(self):
        for prefix in ('mobile', 'whatsapp'):
            self.fields[f'{prefix}_country_code'] = forms.ChoiceField(
                choices=self.COUNTRY_CODES,
                initial='+91',
                required=False,
                label='',
                widget=forms.Select(attrs={
                    'class': 'phone-country-code',
                }),
            )

            self.fields[f'{prefix}_local_number'] = forms.CharField(
                required=False,
                max_length=20,
                label='',
                widget=forms.TextInput(attrs={
                    'class': 'phone-local-number',
                    'placeholder': 'Enter phone number',
                }),
            )

        self.fields['whatsapp_same_as_mobile'] = forms.BooleanField(
            required=False,
            label='Use the same number as Mobile Number',
        )

    def _populate_phone_initial(self, prefix, number):
        if not number:
            return

        try:
            parsed = phonenumbers.parse(number, None)
            self.initial[f'{prefix}_country_code'] = f'+{parsed.country_code}'
            self.initial[f'{prefix}_local_number'] = str(
                parsed.national_number
            )
        except phonenumbers.NumberParseException:
            pass

    def clean(self):
        cleaned_data = super().clean()

        mobile = None
        whatsapp = None

        same_as_mobile = cleaned_data.get(
            'whatsapp_same_as_mobile', False
        )

        mobile_country_code = (
            cleaned_data.get('mobile_country_code') or '+91'
        )
        mobile_local_number = cleaned_data.get('mobile_local_number')

        if mobile_local_number:
            try:
                mobile = normalize_mobile_number(
                    f'{mobile_country_code}{mobile_local_number}'
                )
            except forms.ValidationError as error:
                self.add_error('mobile_local_number', error)

        if same_as_mobile:
            whatsapp = mobile
        else:
            whatsapp_country_code = (
                cleaned_data.get('whatsapp_country_code') or '+91'
            )
            whatsapp_local_number = cleaned_data.get(
                'whatsapp_local_number'
            )

            if whatsapp_local_number:
                try:
                    whatsapp = normalize_mobile_number(
                        f'{whatsapp_country_code}{whatsapp_local_number}'
                    )
                except forms.ValidationError as error:
                    self.add_error('whatsapp_local_number', error)

        cleaned_data['mobile_number'] = mobile
        cleaned_data['whatsapp_number'] = whatsapp

        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)

        instance.mobile_number = self.cleaned_data.get('mobile_number')
        instance.whatsapp_number = self.cleaned_data.get('whatsapp_number')

        if commit:
            instance.save()
            self.save_m2m()

        return instance

class ManagedUserCreationForm(_ManagedUserPhoneMixin, forms.ModelForm):

    first_name = forms.CharField(
        required=True,
        label="First Name",
    )

    organization = forms.ModelChoiceField(
        queryset=Organization.objects.none(),
        label="Organization",
    )

    role = forms.ChoiceField(
        choices=[],
        label="User Role",
    )

    access_scope = forms.ChoiceField(
        choices=[
            ('all', 'All Categories'),
            ('selected', 'Selected Categories Only'),
        ],
        initial='all',
        required=False,
        label='Category Access',
    )

    categories = forms.ModelMultipleChoiceField(
        queryset=Category.objects.none(),
        required=False,
        label='Select Categories',
        widget=forms.SelectMultiple(attrs={
            'class': 'form-control category-multi-select',
        }),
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
        ]

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor

        self._add_phone_fields()

        if actor.is_application_superuser:
            self.fields['organization'].queryset = (
                Organization.objects.filter(is_active=True)
            )

            self.fields['role'].choices = [
                ('company_admin', 'Company Admin'),
            ]

            self.fields.pop('access_scope')
            self.fields.pop('categories')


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

            self.fields['categories'].queryset = Category.objects.none()

            self.fields['access_scope'].required = True

            organization_id = (
                self.data.get('organization')
                if self.is_bound
                else self.initial.get('organization')
            )

            if organization_id:
                self.fields['categories'].queryset = Category.objects.filter(
                    organization_id=organization_id,
                    is_active=True,
                ).order_by('name')

    def clean(self):
        cleaned_data = super().clean()

        if not self.actor.is_application_superuser:
            access_scope = cleaned_data.get('access_scope')
            categories = cleaned_data.get('categories')
            organization = cleaned_data.get('organization')

            if access_scope not in ('all', 'selected'):
                if not self.errors.get('access_scope'):
                    self.add_error(
                        'access_scope',
                        'Select a valid category access option.',
                    )
            elif access_scope == 'selected' and not categories:
                self.add_error(
                    'categories',
                    'Select at least one category.',
                )

            if organization and categories:
                invalid_categories = [
                    cat for cat in categories
                    if cat.organization_id != organization.id
                ]
                if invalid_categories:
                    self.add_error(
                        'categories',
                        'Selected categories must belong to the selected organization.',
                    )

        return cleaned_data


class ManagedUserEditForm(_ManagedUserPhoneMixin, forms.ModelForm):
    first_name = forms.CharField(
        required=True,
        label="First Name",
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
            'is_active',
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._add_phone_fields()

        if self.instance and self.instance.pk:
            self._populate_phone_initial(
                'mobile', self.instance.mobile_number
            )
            self._populate_phone_initial(
                'whatsapp', self.instance.whatsapp_number
            )

            self.initial['whatsapp_same_as_mobile'] = (
                    bool(self.instance.mobile_number)
                    and self.instance.mobile_number == self.instance.whatsapp_number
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

    access_scope = forms.ChoiceField(
        choices=[
            ('all', 'All Categories'),
            ('selected', 'Selected Categories Only'),
        ],
        initial='all',
        required=False,
        label='Category Access',
    )

    categories = forms.ModelMultipleChoiceField(
        queryset=Category.objects.none(),
        required=False,
        label='Select Categories',
        widget=forms.SelectMultiple(attrs={
            'class': 'form-control category-multi-select',
        }),
    )

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor

        if actor.is_application_superuser:
            self.fields['organization'].queryset = (
                Organization.objects.filter(is_active=True)
            )
            self.fields['role'].choices = [
                ('company_admin', 'Company Admin'),
            ]

            # Company Admins have unrestricted category access.
            self.fields.pop('access_scope')
            self.fields.pop('categories')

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

            self.fields['access_scope'].required = True

            organization_id = (
                self.data.get('organization')
                if self.is_bound
                else self.initial.get('organization')
            )

            if organization_id:
                self.fields['categories'].queryset = (
                    Category.objects.filter(
                        organization_id=organization_id,
                        is_active=True,
                    ).order_by('name')
                )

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

        if not self.actor.is_application_superuser:
            access_scope = cleaned_data.get('access_scope')
            categories = cleaned_data.get('categories')

            if access_scope not in ('all', 'selected'):
                if not self.errors.get('access_scope'):
                    self.add_error(
                        'access_scope',
                        'Select a valid category access option.',
                    )
            elif access_scope == 'selected' and not categories:
                self.add_error(
                    'categories',
                    'Select at least one category.',
                )

            if organization and categories:
                invalid_categories = [
                    cat for cat in categories
                    if cat.organization_id != organization.id
                ]
                if invalid_categories:
                    self.add_error(
                        'categories',
                        'Selected categories must belong to the selected organization.',
                    )

        return cleaned_data
