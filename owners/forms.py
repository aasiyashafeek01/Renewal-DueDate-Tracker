from django import forms
from django.core.exceptions import ValidationError

from django.db.models import Q
from django.db import models

from accounts.phone_utils import normalize_mobile_number
from organizations.models import OrganizationMembership

from .models import Owner, OwnerType


class OwnerTypeForm(forms.ModelForm):
    class Meta:
        model = OwnerType
        fields = ['name']
        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g. Employee, Customer, Supplier, Tenant',
            }),
        }

    def __init__(self, *args, organization=None, **kwargs):
        self.organization = organization
        super().__init__(*args, **kwargs)

    def clean_name(self):
        name = ' '.join((self.cleaned_data.get('name') or '').split())
        if not name:
            raise forms.ValidationError('Owner type name is required.')
        if self.organization is not None:
            qs = OwnerType.objects.filter(
                organization=self.organization,
                name__iexact=name,
            )
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError(
                    'An owner type with this name already exists in this organization.'
                )
        return name


class OwnerForm(forms.ModelForm):
    class Meta:
        model = Owner
        fields = [
            'name',
            'owner_type',
            'is_category_level_owner',
            'email_alert_type',
            'primary_email',
            'primary_mobile',
            'whatsapp_number',
            'secondary_email',
            'secondary_mobile',
            'is_active',
            'alert_frequency',
        ]
        labels = {
            'name': 'Owner Name',
            'owner_type': 'Owner Type',
            'is_category_level_owner': 'Category Level Owner Eligible',
            'email_alert_type': 'Email Alert Type',
            'primary_email': 'Primary Email ID',
            'primary_mobile': 'Primary Mobile Number',
            'whatsapp_number': 'WhatsApp Number',
            'secondary_email': 'Secondary Email ID',
            'secondary_mobile': 'Secondary Mobile Number',
            'is_active': 'Active',
            'alert_frequency': 'Email Alert Frequency',
        }

    def __init__(self, *args, organization=None, **kwargs):
        self.organization = organization
        super().__init__(*args, **kwargs)

        if organization is not None:
            qs = OwnerType.objects.filter(organization=organization)
            if self.instance and self.instance.pk and self.instance.owner_type_id:
                qs = qs.filter(Q(is_active=True) | Q(pk=self.instance.owner_type_id))
            else:
                qs = qs.filter(is_active=True)
            self.fields['owner_type'].queryset = qs.order_by('name')

        for field_name in ('primary_mobile', 'whatsapp_number', 'secondary_mobile'):
            self.fields[field_name].help_text = (
                'Optional. Include country code (e.g. +919876543210).'
            )

    def _clean_phone_field(self, field_name):
        raw_value = self.cleaned_data.get(field_name)
        try:
            normalized = normalize_mobile_number(raw_value)
        except ValidationError as exc:
            raise forms.ValidationError(exc.messages)
        return normalized or ''

    def clean_primary_mobile(self):
        return self._clean_phone_field('primary_mobile')

    def clean_whatsapp_number(self):
        return self._clean_phone_field('whatsapp_number')

    def clean_secondary_mobile(self):
        return self._clean_phone_field('secondary_mobile')

    def clean_owner_type(self):
        owner_type = self.cleaned_data.get('owner_type')
        if owner_type and self.organization is not None:
            if owner_type.organization_id != self.organization.id:
                raise forms.ValidationError(
                    'Selected owner type does not belong to this organization.'
                )
            is_new_or_changed = (
                not self.instance.pk
                or self.instance.owner_type_id != owner_type.id
            )
            if is_new_or_changed and not owner_type.is_active:
                raise forms.ValidationError('Selected owner type is inactive.')
        return owner_type


class OrganizationOwnersForm(forms.Form):
    owners = forms.ModelMultipleChoiceField(
        queryset=Owner.objects.none(),
        required=True,
        label='Company-level Owners',
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, organization=None, **kwargs):
        self.organization = organization
        super().__init__(*args, **kwargs)
        if organization is not None:
            self.fields['owners'].queryset = Owner.objects.filter(
                organization=organization,
                is_active=True,
                is_category_level_owner=True,
            ).order_by('name')

    def clean_owners(self):
        owners = list(self.cleaned_data.get('owners') or [])
        if not owners:
            raise forms.ValidationError(
                'At least one active Company-level Owner is required.'
            )
        for owner in owners:
            if self.organization is not None and owner.organization_id != self.organization.id:
                raise forms.ValidationError(
                    'All company-level owners must belong to this organization.'
                )
            if not owner.is_active or not owner.is_category_level_owner:
                raise forms.ValidationError(
                    'Company-level owners must be active and eligible for category-level ownership.'
                )
        return owners

class CategoryOwnersForm(forms.Form):
    owners = forms.ModelMultipleChoiceField(
        queryset=Owner.objects.none(),
        required=False,
        label='Category-level Owners',
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, category=None, **kwargs):
        self.category = category
        super().__init__(*args, **kwargs)

        if category is not None:
            self.fields['owners'].queryset = Owner.objects.filter(
                organization=category.organization,
                is_active=True,
                is_category_level_owner=True,
            ).order_by('name')

    def clean_owners(self):
        owners = list(self.cleaned_data.get('owners') or [])

        if len(owners) > 3:
            raise forms.ValidationError(
                'A category cannot have more than 3 active Owners.'
            )

        for owner in owners:
            if (
                    self.category is not None
                    and owner.organization_id != self.category.organization_id
            ):
                raise forms.ValidationError(
                    'All selected Owners must belong to this organization.'
                )

            if not owner.is_active or not owner.is_category_level_owner:
                raise forms.ValidationError(
                    'Only active, eligible Owners can be assigned.'
                )

        return owners


class CategoryUserAccessForm(forms.Form):
    identifier = forms.CharField(
        required=True,
        label='User ID or email',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter user ID, username or email address',
        }),
    )

    def clean_identifier(self):
        identifier = self.cleaned_data['identifier'].strip()

        if not identifier:
            raise forms.ValidationError(
                'Enter a user ID, username or email address.'
            )

        return identifier