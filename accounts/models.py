
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from .phone_utils import normalize_mobile_number

class User(AbstractUser):

    email = models.EmailField(
        unique=True,
        null=True,
        blank=True,
    )

    user_id = models.CharField(
        max_length=50,
        unique=True,
        null=True,
        blank=True,
    )

    mobile_number = models.CharField(
        max_length=20,
        unique=True,
        null=True,
        blank=True,
    )

    whatsapp_number = models.CharField(
        max_length=20,
        null=True,
        blank=True,
    )

    must_change_password = models.BooleanField(default=False)

    is_application_superuser = models.BooleanField(default=False)

    def _normalize_identifiers(self):
        if self.username is not None:
            self.username = self.username.strip()

        if self.email is not None:
            normalized_email = self.email.strip().lower()
            self.email = normalized_email or None

        if self.user_id is not None:
            normalized_user_id = self.user_id.strip()
            self.user_id = normalized_user_id or None

        self.mobile_number = normalize_mobile_number(self.mobile_number)
        self.whatsapp_number = normalize_mobile_number(self.whatsapp_number)

    def clean(self):
        super().clean()
        self._normalize_identifiers()

        # Prevent cross-field identifier collisions that would cause
        # MultipleObjectsReturned in IdentifierBackend.
        checks = [
            ('username', self.username),
            ('email', self.email),
            ('user_id', self.user_id),
            ('mobile_number', self.mobile_number),
        ]

        errors = {}
        others = User.objects.exclude(pk=self.pk)
        for field_name, value in checks:
            if not value:
                continue
            collision = others.filter(
                Q(username__iexact=value)
                | Q(email__iexact=value)
                | Q(user_id__iexact=value)
                | Q(mobile_number=value)
            ).exists()
            if collision:
                errors[field_name] = (
                    f'"{value}" conflicts with an existing user identifier.'
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self._normalize_identifiers()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.email or self.user_id or self.mobile_number or self.username
