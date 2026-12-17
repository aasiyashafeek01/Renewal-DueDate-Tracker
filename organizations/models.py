from django.conf import settings
from django.db import models


class Organization(models.Model):
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, unique=True)

    timezone_name = models.CharField(
        max_length=50,
        default='Asia/Kolkata'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='organizations_created'
    )

    def __str__(self):
        return self.name

class OrganizationMembership(models.Model):

    ROLE_CHOICES = [
        ('company_admin', 'Company Admin'),
        ('regular_user', 'Regular User'),
        ('viewer', 'Viewer'),
    ]

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='memberships'
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='organization_memberships'
    )

    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES
    )

    joined_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'user'],
                name='unique_user_organization'
            )
        ]
        indexes = [
            models.Index(
                fields=['user', 'is_active'],
                name='idx_orgmem_user_active',
            ),
            models.Index(
                fields=['organization', 'role', 'is_active'],
                name='idx_orgmem_org_role_act',
            ),
        ]

    def __str__(self):
        return f'{self.user} - {self.organization} ({self.role})'