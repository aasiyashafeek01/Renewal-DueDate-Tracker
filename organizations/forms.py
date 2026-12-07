from django import forms
from .models import Organization


class OrganizationForm(forms.ModelForm):

    class Meta:
        model = Organization

        fields = [
            'name',
            'code',
            'timezone_name',
        ]

        labels = {
            'name': 'Organization Name',
            'code': 'Organization Code',
            'timezone_name': 'Time Zone',
        }

        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Enter organization name',
            }),
            'code': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Enter unique organization code',
            }),
            'timezone_name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g. Asia/Kolkata',
            }),
        }