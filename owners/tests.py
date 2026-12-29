from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from organizations.models import (
    MembershipCategoryPermission,
    Organization,
    OrganizationMembership,
)
from tracker.models import Category

from .models import CategoryOwner, Owner, OwnerType


User = get_user_model()


class OwnerCategoryPermissionTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='own_super',
            password='Password123!',
            is_application_superuser=True,
        )
        self.admin = User.objects.create_user(
            username='own_admin',
            password='Password123!',
        )
        self.regular = User.objects.create_user(
            username='own_regular',
            password='Password123!',
        )
        self.viewer = User.objects.create_user(
            username='own_viewer',
            password='Password123!',
        )

        self.org = Organization.objects.create(
            name='Owner Corp',
            code='OWNCO',
            created_by=self.superuser,
        )

        OrganizationMembership.objects.create(
            organization=self.org,
            user=self.admin,
            role='company_admin',
        )
        reg_mem = OrganizationMembership.objects.create(
            organization=self.org,
            user=self.regular,
            role='regular_user',
            has_all_categories=False,
        )
        view_mem = OrganizationMembership.objects.create(
            organization=self.org,
            user=self.viewer,
            role='viewer',
            has_all_categories=False,
        )

        self.cat_allowed = Category.objects.create(organization=self.org, name='Allowed Fleet')
        self.cat_hidden = Category.objects.create(organization=self.org, name='Restricted HR')

        MembershipCategoryPermission.objects.create(
            membership=reg_mem,
            category=self.cat_allowed,
            granted_by=self.admin,
        )
        MembershipCategoryPermission.objects.create(
            membership=view_mem,
            category=self.cat_allowed,
            granted_by=self.admin,
        )

        self.owner_type = OwnerType.objects.create(organization=self.org, name='Employee')
        self.eligible_owner = Owner.objects.create(
            organization=self.org,
            name='Fleet Manager',
            owner_type=self.owner_type,
            is_category_level_owner=True,
            primary_email='fleet@ownerco.com',
        )

    def test_regular_user_cannot_view_or_assign_unassigned_category_owners(self):
        self.client.force_login(self.regular)

        # Permitted category works
        self.assertEqual(
            self.client.get(
                reverse('owners:category_owners', args=[self.org.id, self.cat_allowed.id])
            ).status_code,
            200,
        )

        # Direct URL to unassigned category_owners blocked
        self.assertEqual(
            self.client.get(
                reverse('owners:category_owners', args=[self.org.id, self.cat_hidden.id])
            ).status_code,
            403,
        )

        # Direct GET/POST to owner_create in category_mode for unassigned category blocked
        create_url = reverse('owners:owner_create', args=[self.org.id])
        self.assertEqual(
            self.client.get(
                create_url,
                {'category_owner': '1', 'category_id': self.cat_hidden.id},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                create_url,
                {
                    'category_owner': '1',
                    'category_id': self.cat_hidden.id,
                    'action': 'assign',
                    'owner_id': self.eligible_owner.id,
                },
            ).status_code,
            403,
        )
        self.assertFalse(
            CategoryOwner.objects.filter(category=self.cat_hidden, owner=self.eligible_owner).exists()
        )

    def test_regular_user_can_assign_owner_to_permitted_category_via_owner_create(self):
        self.client.force_login(self.regular)

        resp = self.client.post(
            reverse('owners:owner_create', args=[self.org.id]),
            {
                'category_owner': '1',
                'category_id': self.cat_allowed.id,
                'action': 'assign',
                'owner_id': self.eligible_owner.id,
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            CategoryOwner.objects.filter(category=self.cat_allowed, owner=self.eligible_owner).exists()
        )

    def test_existing_role_restrictions_preserved(self):
        # Viewer cannot view category_owners or create/assign owners even on permitted category
        self.client.force_login(self.viewer)
        self.assertEqual(
            self.client.get(
                reverse('owners:category_owners', args=[self.org.id, self.cat_allowed.id])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse('owners:owner_create', args=[self.org.id])).status_code,
            403,
        )

        # Regular user still cannot access Company Admin-only owner type & category management routes
        self.client.force_login(self.regular)
        self.assertEqual(
            self.client.get(reverse('owners:owner_type_list', args=[self.org.id])).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse('owners:category_manage', args=[self.org.id, self.cat_allowed.id])).status_code,
            403,
        )
