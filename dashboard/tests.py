
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from organizations.models import Organization, OrganizationMembership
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
