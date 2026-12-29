
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from organizations.models import (
    MembershipCategoryPermission,
    Organization,
    OrganizationMembership,
)
from tracker.models import Category, RenewalItem


User = get_user_model()


class DashboardAccessTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='superuser',
            password='Password123!',
            is_application_superuser=True,
        )

        self.user = User.objects.create_user(
            username='regularuser',
            password='Password123!',
        )

        self.org1 = Organization.objects.create(
            name='Company One',
            code='COMP001',
        )
        self.org2 = Organization.objects.create(
            name='Company Two',
            code='COMP002',
        )
        self.inactive_org = Organization.objects.create(
            name='Inactive Company',
            code='COMP003',
            is_active=False,
        )

        self.membership = OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.user,
            role='regular_user',
        )

    def test_superuser_sees_all_active_organizations(self):
        self.client.force_login(self.superuser)

        response = self.client.get(reverse('dashboard:home'))

        self.assertEqual(response.status_code, 200)

        companies = response.context['companies']
        organization_names = [
            company['organization'].name for company in companies
        ]

        self.assertIn('Company One', organization_names)
        self.assertIn('Company Two', organization_names)
        self.assertNotIn('Inactive Company', organization_names)

    def test_regular_user_sees_only_authorized_organizations(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse('dashboard:home'))

        self.assertEqual(response.status_code, 200)

        companies = response.context['companies']
        organization_names = [
            company['organization'].name for company in companies
        ]

        self.assertIn('Company One', organization_names)
        self.assertNotIn('Company Two', organization_names)
        self.assertNotIn('Inactive Company', organization_names)

    def test_inactive_membership_does_not_grant_access(self):
        self.membership.is_active = False
        self.membership.save()

        self.client.force_login(self.user)

        response = self.client.get(reverse('dashboard:home'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['companies'], [])

    def test_user_can_access_authorized_organization_dashboard(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('dashboard:organization', args=[self.org1.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['organization'], self.org1)
        self.assertEqual(response.context['role'], 'Regular User')

    def test_user_cannot_access_unauthorized_organization(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('dashboard:organization', args=[self.org2.pk])
        )

        self.assertEqual(response.status_code, 404)

    def test_user_cannot_access_organization_with_inactive_membership(self):
        self.membership.is_active = False
        self.membership.save()

        self.client.force_login(self.user)

        response = self.client.get(
            reverse('dashboard:organization', args=[self.org1.pk])
        )

        self.assertEqual(response.status_code, 404)

    def test_inactive_organization_is_not_accessible(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse('dashboard:organization', args=[self.inactive_org.pk])
        )

        self.assertEqual(response.status_code, 404)

    def test_superuser_can_access_any_active_organization(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse('dashboard:organization', args=[self.org2.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['role'], 'Super User')


class OrganizationDashboardDataTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username='companyadmin',
            password='Password123!',
        )

        self.organization = Organization.objects.create(
            name='Test Company',
            code='TEST001',
        )

        OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.user,
            role='company_admin',
        )

        self.category = Category.objects.create(
            organization=self.organization,
            name='Insurance',
        )

        self.today = timezone.localdate()

    def create_item(self, name, due_date, status='active'):
        return RenewalItem.objects.create(
            organization=self.organization,
            category=self.category,
            item_name=name,
            due_date=due_date,
            status=status,
            created_by=self.user,
        )

    def test_dashboard_displays_correct_item_counts(self):
        self.create_item(
            'Overdue Policy',
            self.today - timedelta(days=5),
        )
        self.create_item(
            'Upcoming Policy',
            self.today + timedelta(days=10),
        )
        self.create_item(
            'Future Policy',
            self.today + timedelta(days=60),
        )
        self.create_item(
            'Cancelled Policy',
            self.today + timedelta(days=5),
            status='cancelled',
        )

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                'dashboard:organization',
                args=[self.organization.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_active'], 3)
        self.assertEqual(response.context['upcoming_count'], 1)
        self.assertEqual(response.context['overdue_count'], 1)

    def test_dashboard_displays_expected_items(self):
        overdue = self.create_item(
            'Overdue Policy',
            self.today - timedelta(days=5),
        )
        upcoming = self.create_item(
            'Upcoming Policy',
            self.today + timedelta(days=10),
        )

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                'dashboard:organization',
                args=[self.organization.pk],
            )
        )

        self.assertContains(response, 'Upcoming Policy')
        self.assertContains(response, 'Overdue Policy')

        self.assertEqual(
            list(response.context['upcoming_items']),
            [upcoming],
        )
        self.assertEqual(
            list(response.context['overdue_items']),
            [overdue],
        )


class DashboardCategoryPermissionTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='dash_super',
            password='Password123!',
            is_application_superuser=True,
        )
        self.admin = User.objects.create_user(
            username='dash_admin',
            password='Password123!',
        )
        self.regular_one = User.objects.create_user(
            username='dash_reg_one',
            password='Password123!',
        )
        self.viewer_one = User.objects.create_user(
            username='dash_view_one',
            password='Password123!',
        )
        self.regular_all = User.objects.create_user(
            username='dash_reg_all',
            password='Password123!',
        )

        self.organization = Organization.objects.create(
            name='Dashboard Perm Corp',
            code='DASHPERM',
        )

        OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.admin,
            role='company_admin',
        )
        reg_mem = OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.regular_one,
            role='regular_user',
            has_all_categories=False,
        )
        view_mem = OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.viewer_one,
            role='viewer',
            has_all_categories=False,
        )
        OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.regular_all,
            role='regular_user',
            has_all_categories=True,
        )

        self.cat_a = Category.objects.create(organization=self.organization, name='Cat A')
        self.cat_b = Category.objects.create(organization=self.organization, name='Cat B')

        MembershipCategoryPermission.objects.create(membership=reg_mem, category=self.cat_a, granted_by=self.admin)
        MembershipCategoryPermission.objects.create(membership=view_mem, category=self.cat_a, granted_by=self.admin)

        today = timezone.localdate()
        self.item_a_upcoming = RenewalItem.objects.create(
            organization=self.organization,
            category=self.cat_a,
            item_name='Allowed Upcoming',
            due_date=today + timedelta(days=5),
            created_by=self.admin,
        )
        self.item_b_upcoming = RenewalItem.objects.create(
            organization=self.organization,
            category=self.cat_b,
            item_name='Secret Upcoming',
            due_date=today + timedelta(days=5),
            created_by=self.admin,
        )
        self.item_b_overdue = RenewalItem.objects.create(
            organization=self.organization,
            category=self.cat_b,
            item_name='Secret Overdue',
            due_date=today - timedelta(days=2),
            created_by=self.admin,
        )

    def test_restricted_users_only_see_permitted_category_counts_and_items(self):
        for restricted_user in (self.regular_one, self.viewer_one):
            self.client.force_login(restricted_user)
            response = self.client.get(reverse('dashboard:organization', args=[self.organization.pk]))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context['total_active'], 1)
            self.assertEqual(response.context['upcoming_count'], 1)
            self.assertEqual(response.context['overdue_count'], 0)
            self.assertEqual(list(response.context['upcoming_items']), [self.item_a_upcoming])
            self.assertEqual(list(response.context['overdue_items']), [])
            self.assertEqual(list(response.context['recent_items']), [self.item_a_upcoming])
            self.assertContains(response, 'Allowed Upcoming')
            self.assertNotContains(response, 'Secret Upcoming')
            self.assertNotContains(response, 'Secret Overdue')

    def test_all_categories_user_admin_and_superuser_see_all_counts(self):
        for full_user in (self.regular_all, self.admin, self.superuser):
            self.client.force_login(full_user)
            response = self.client.get(reverse('dashboard:organization', args=[self.organization.pk]))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context['total_active'], 3)
            self.assertEqual(response.context['upcoming_count'], 2)
            self.assertEqual(response.context['overdue_count'], 1)
