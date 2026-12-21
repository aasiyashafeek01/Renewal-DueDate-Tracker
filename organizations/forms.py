from django import forms
from .models import Organization
from tracker.models import Category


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


class MembershipCategoryPermissionForm(forms.Form):
    has_all_categories = forms.BooleanField(
        required=False,
        label='Grant access to all categories (including future categories)',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
    categories = forms.ModelMultipleChoiceField(
        queryset=Category.objects.none(),
        required=False,
        label='Allowed Categories',
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        if organization is not None:
            self.fields['categories'].queryset = Category.objects.filter(
                organization=organization,
            ).order_by('name')

    def clean_categories(self):
        categories = self.cleaned_data.get('categories')
        if self.organization is not None and categories is not None:
            for category in categories:
                if category.organization_id != self.organization.id:
                    raise forms.ValidationError(
                        'Selected category does not belong to this organization.'
                    )
        return categories