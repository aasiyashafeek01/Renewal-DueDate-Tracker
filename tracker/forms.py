
from datetime import date

from django import forms

from .models import Category, RenewalItem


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

    class Meta:
        model = RenewalItem
        fields = [
            'item_name', 'category', 'reference_number',
            'issue_date', 'due_date', 'issuing_authority',
            'description', 'owner_name', 'owner_email',
            'renewal_cost', 'currency',
        ]

        widgets = {
            'issue_date': forms.DateInput(attrs={'type': 'date'}),
            'due_date': forms.DateInput(attrs={'type': 'date'}),
            'description': forms.Textarea(attrs={'rows': 4}),
            'renewal_cost': forms.NumberInput(attrs={'min': 0, 'step': '0.01'}),
        }

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['category'].queryset = Category.objects.filter(
            organization=organization,
            is_active=True,
        ).order_by('name')

        if self.instance and self.instance.pk:
            self.fields['category'].queryset = Category.objects.filter(
                organization=organization,
            ).order_by('name')

        if not self.instance.pk:
            self.fields['issue_date'].initial = date.today()
