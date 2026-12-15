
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
