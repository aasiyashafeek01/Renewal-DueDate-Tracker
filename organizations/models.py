from django.conf import settings
from django.core.exceptions import ValidationError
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
    has_all_categories = models.BooleanField(default=False)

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


class MembershipCategoryPermission(models.Model):
    """Grants a Regular User or Viewer access to a specific Category within an Organization."""

    membership = models.ForeignKey(
        OrganizationMembership,
        on_delete=models.CASCADE,
        related_name='category_permissions',
    )

    category = models.ForeignKey(
        'tracker.Category',
        on_delete=models.CASCADE,
        related_name='membership_permissions',
    )

    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='granted_category_permissions',
    )

    granted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['membership', 'category'],
                name='uniq_membership_category_perm',
            ),
        ]
        indexes = [
            models.Index(
                fields=['membership', 'category'],
                name='idx_memcat_mem_cat',
            ),
        ]

    def clean(self):
        super().clean()
        if self.membership_id and self.category_id:
            if self.membership.organization_id != self.category.organization_id:
                raise ValidationError(
                    'Category permission must belong to the same organization as the membership.'
                )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.membership.user} -> {self.category.name}'