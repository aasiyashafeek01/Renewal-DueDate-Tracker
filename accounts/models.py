
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):

    email = models.EmailField(
        unique=True,
        null=True,
        blank=True
    )

    user_id = models.CharField(
        max_length=50,
        unique=True,
        null=True,
        blank=True
    )

    mobile_number = models.CharField(
        max_length=20,
        unique=True,
        null=True,
        blank=True
    )

    def __str__(self):
        return self.email or self.user_id or self.mobile_number or self.username
