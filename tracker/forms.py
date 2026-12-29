
from datetime import date

from django import forms
from django.db import models

from organizations.permissions import (
    can_access_category,
    get_permitted_categories,
)

from .models import Category, RenewalItem

from owners.models import Owner

class CategoryForm(forms.ModelForm):

    class Meta:
        model = Category
        fields = ['name', 'description', 'default_alert_days', 'is_active']

        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'Enter category name'}),
            'description': forms.Textarea(attrs={'rows': 3}),
            'default_alert_days': forms.NumberInput(attrs={'min': 0}),
        }


class RenewalItemForm(forms.ModelForm):

    owner = forms.ModelChoiceField(
        queryset=Owner.objects.none(),
        required=False,
        empty_label='Search and select an owner',
        widget=forms.Select(attrs={
            'class': 'owner-autocomplete-select',
            'data-placeholder': 'Type owner name or email...',
        }),
        label='Document Level Owner',
    )

    class Meta:
        model = RenewalItem
        fields = [
            'item_name', 'category', 'reference_number',
            'issue_date', 'due_date', 'issuing_authority',
            'description', 'owner',
            'renewal_cost', 'currency',
        ]

        widgets = {
            'issue_date': forms.DateInput(attrs={'type': 'date'}),
            'due_date': forms.DateInput(attrs={'type': 'date'}),
            'description': forms.Textarea(attrs={'rows': 4}),
            'renewal_cost': forms.NumberInput(attrs={'min': 0, 'step': '0.01'}),
        }

    def __init__(self, *args, organization, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.user = user

        include_inactive = bool(self.instance and self.instance.pk)

        if user is not None:
            self.fields['category'].queryset = get_permitted_categories(
                user,
                organization,
                include_inactive=include_inactive,
            )
        elif include_inactive:
            self.fields['category'].queryset = Category.objects.filter(
                organization=organization,
            ).order_by('name')
        else:
            self.fields['category'].queryset = Category.objects.filter(
                organization=organization,
                is_active=True,
            ).order_by('name')

        # Only active Owners from this organization can be newly selected.
        owner_queryset = Owner.objects.filter(
            organization=organization,
            is_active=True,
        )

        # Preserve an existing inactive Owner when editing an old item.
        if include_inactive and self.instance.owner_id:
            owner_queryset = Owner.objects.filter(
                models.Q(
                    organization=organization,
                    is_active=True,
                ) | models.Q(
                    pk=self.instance.owner_id,
                    organization=organization,
                )
            )

        self.fields['owner'].queryset = owner_queryset.order_by('name')

        if not self.instance.pk:
            self.fields['issue_date'].initial = date.today()

    def clean_category(self):
        category = self.cleaned_data.get('category')
        if (
            self.user is not None
            and category is not None
            and not can_access_category(self.user, self.organization, category)
        ):
            raise forms.ValidationError(
                'You do not have permission to access the selected category.'
            )
        return category



class ExcelImportForm(forms.Form):
    excel_file = forms.FileField(
        label='Select Excel File',
        help_text='Upload an .xlsx file (maximum size: 5 MB).',
    )

    def clean_excel_file(self):
        uploaded_file = self.cleaned_data['excel_file']

        if not uploaded_file.name.lower().endswith('.xlsx'):
            raise forms.ValidationError(
                'Only .xlsx Excel files are supported.'
            )

        if uploaded_file.size > 5 * 1024 * 1024:
            raise forms.ValidationError(
                'File size cannot exceed 5 MB.'
            )

        return uploaded_file


class CategoryAccessForm(forms.Form):
    ACCESS_CHOICES = [
        ('all', 'All Categories'),
        ('selected', 'Selected Categories'),
    ]

    access_type = forms.ChoiceField(
        choices=ACCESS_CHOICES,
        widget=forms.RadioSelect,
        label='Category Access',
    )

    categories = forms.ModelMultipleChoiceField(
        queryset=Category.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label='Select Categories',
    )

    def __init__(self, *args, organization, membership, **kwargs):
        super().__init__(*args, **kwargs)

        self.organization = organization
        self.membership = membership

        self.fields['categories'].queryset = Category.objects.filter(
            organization=organization,
            is_active=True,
        ).order_by('name')

        if not self.is_bound:
            self.initial['access_type'] = (
                'all' if membership.has_all_categories else 'selected'
            )

            if not membership.has_all_categories:
                self.initial['categories'] = (
                    membership.category_permissions.filter(
                        category__is_active=True,
                        category__organization=organization,
                    ).values_list('category_id', flat=True)
                )

    def clean(self):
        cleaned_data = super().clean()

        access_type = cleaned_data.get('access_type')
        categories = cleaned_data.get('categories')

        if access_type == 'selected' and not categories:
            self.add_error(
                'categories',
                'Select at least one category when using Selected Categories.',
            )

        return cleaned_data

