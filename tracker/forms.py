from django import forms

from .models import Category


class CategoryForm(forms.ModelForm):

    class Meta:
        model = Category
        fields = ['name', 'description', 'default_alert_days', 'is_active']

        widgets = {
            'name': forms.TextInput(attrs={
                'placeholder': 'Enter category name',
            }),
            'description': forms.Textarea(attrs={
                'rows': 3,
            }),
            'default_alert_days': forms.NumberInput(attrs={
                'min': 0,
            }),
        }