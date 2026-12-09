from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction

from tracker.models import Category

from .models import (
    NotificationContact,
    NotificationPreference,
    NotificationSchedule,
)


class NotificationScheduleForm(forms.ModelForm):

    class Meta:
        model = NotificationSchedule
        fields = ['digest_day', 'digest_time', 'look_ahead_days', 'is_enabled']
        labels = {
            'digest_day': 'Weekly Digest Day',
            'digest_time': 'Weekly Digest Time',
            'look_ahead_days': 'Digest Look-Ahead Window (Days)',
            'is_enabled': 'Weekly Digest Enabled',
        }
        widgets = {
            'digest_time': forms.TimeInput(attrs={'type': 'time'}),
            'look_ahead_days': forms.NumberInput(attrs={'min': 1}),
        }

    def clean_look_ahead_days(self):
        days = self.cleaned_data.get('look_ahead_days')
        if days is None or days < 1:
            raise ValidationError('Look-ahead window must be at least 1 day.')
        return days


class _BaseContactWithPreferenceForm(forms.ModelForm):

    level = None

    frequency = forms.ChoiceField(
        choices=NotificationPreference.FREQUENCY_CHOICES,
        initial='weekly',
        label='Alert Frequency',
    )
    grouping = forms.ChoiceField(
        choices=NotificationPreference.GROUPING_CHOICES,
        initial='all',
        label='Email Grouping',
    )
    alerts_enabled = forms.BooleanField(
        required=False,
        initial=True,
        label='Email Alerts Enabled',
    )

    def __init__(self, *args, organization, **kwargs):
        self.organization = organization
        super().__init__(*args, **kwargs)

        # Ensure model-level clean() validates against the target organization & level.
        self.instance.organization = organization
        self.instance.level = self.level

        if self.instance.pk:
            preference = getattr(self.instance, 'preference', None)
            if preference is not None:
                self.fields['frequency'].initial = preference.frequency
                self.fields['grouping'].initial = preference.grouping
                self.fields['alerts_enabled'].initial = preference.is_enabled
        else:
            self.fields['is_active'].initial = True

    def clean(self):
        cleaned_data = super().clean()
        self.instance.organization = self.organization
        self.instance.level = self.level

        if (
            self.level == 'organization'
            and cleaned_data.get('is_active') is False
        ):
            other_active_qs = NotificationContact.objects.filter(
                organization=self.organization,
                level='organization',
                is_active=True,
            )
            if self.instance.pk:
                other_active_qs = other_active_qs.exclude(pk=self.instance.pk)
            if not other_active_qs.exists():
                raise ValidationError(
                    'Each organization must have at least one active organization-level contact.'
                )

        return cleaned_data

    def save(self, commit=True):
        contact = super().save(commit=False)
        contact.organization = self.organization
        contact.level = self.level
        if commit:
            with transaction.atomic():
                contact.save()
                NotificationPreference.objects.update_or_create(
                    contact=contact,
                    defaults={
                        'frequency': self.cleaned_data['frequency'],
                        'grouping': self.cleaned_data['grouping'],
                        'is_enabled': self.cleaned_data['alerts_enabled'],
                    },
                )
        return contact


class OrgNotificationContactForm(_BaseContactWithPreferenceForm):

    level = 'organization'

    class Meta:
        model = NotificationContact
        fields = ['name', 'email', 'is_active']
        labels = {
            'name': 'Contact Name',
            'email': 'Email Address',
            'is_active': 'Active',
        }


class CategoryNotificationContactForm(_BaseContactWithPreferenceForm):

    level = 'category'

    class Meta:
        model = NotificationContact
        fields = ['category', 'name', 'email', 'is_active']
        labels = {
            'category': 'Category',
            'name': 'Contact Name',
            'email': 'Email Address',
            'is_active': 'Active',
        }

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, organization=organization, **kwargs)
        if self.instance.pk:
            self.fields['category'].queryset = Category.objects.filter(
                organization=organization,
            ).order_by('name')
        else:
            self.fields['category'].queryset = Category.objects.filter(
                organization=organization,
                is_active=True,
            ).order_by('name')


class ItemContactPreferenceForm(forms.ModelForm):

    class Meta:
        model = NotificationPreference
        fields = ['frequency', 'grouping', 'is_enabled']
        labels = {
            'frequency': 'Alert Frequency',
            'grouping': 'Email Grouping',
            'is_enabled': 'Email Alerts Enabled',
        }
