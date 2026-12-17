
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Organization

User = get_user_model()


class OrganizationCreationTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='TestPassword123!',
            is_application_superuser=True,
        )

    def test_organization_creation_page_requires_login(self):
        response = self.client.get(
            reverse('organizations:organization_create')
        )

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={reverse('organizations:organization_create')}"
        )

    def test_organization_creation_page_loads(self):
        self.client.login(
            username='testuser',
            password='TestPassword123!'
        )

        response = self.client.get(
            reverse('organizations:organization_create')
        )

        self.assertEqual(response.status_code, 200)

    def test_ordinary_user_cannot_manage_organizations(self):
        ordinary_user = User.objects.create_user(
            username='ordinaryuser',
            email='ordinary@example.com',
            password='TestPassword123!',
        )

        self.client.force_login(ordinary_user)

        response = self.client.get(
            reverse('organizations:organization_list')
        )

        self.assertEqual(response.status_code, 403)

    def test_organization_can_be_created(self):
        self.client.login(
            username='testuser',
            password='TestPassword123!'
        )

        response = self.client.post(
            reverse('organizations:organization_create'),
            {
                'name': 'Test Organization',
                'code': 'TEST002',
                'timezone_name': 'Asia/Kolkata',
            }
        )

        organization = Organization.objects.get(code='TEST002')

        self.assertEqual(organization.name, 'Test Organization')
        self.assertEqual(organization.created_by, self.user)
        self.assertRedirects(
            response,
            reverse('organizations:organization_create')
        )

    def test_duplicate_organization_code_is_rejected(self):
        Organization.objects.create(
            name='First Company',
            code='COMP001',
            timezone_name='Asia/Kolkata',
        )

        self.client.login(
            username='testuser',
            password='TestPassword123!'
        )

        response = self.client.post(
            reverse('organizations:organization_create'),
            {
                'name': 'Second Company',
                'code': 'COMP001',
                'timezone_name': 'Asia/Kolkata',
            }
        )

        self.assertEqual(Organization.objects.count(), 1)
        self.assertEqual(response.status_code, 200)

    def test_organization_list_page_loads(self):
        self.client.login(
            username='testuser',
            password='TestPassword123!'
        )

        response = self.client.get(
            reverse('organizations:organization_list')
        )

        self.assertEqual(response.status_code, 200)

    def test_organization_list_displays_organizations(self):
        Organization.objects.create(
            name='Test Company',
            code='TEST001',
            timezone_name='Asia/Kolkata',
        )

        self.client.login(
            username='testuser',
            password='TestPassword123!'
        )

        response = self.client.get(
            reverse('organizations:organization_list')
        )

        self.assertContains(response, 'Test Company')
        self.assertContains(response, 'TEST001')

    def test_organization_edit_page_loads(self):
        self.client.login(
            username='testuser',
            password='TestPassword123!'
        )

        organization = Organization.objects.create(
            name='Test Company',
            code='TEST001',
        )

        response = self.client.get(
            reverse(
                'organizations:organization_update',
                args=[organization.pk]
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Edit Organization')

    def test_organization_can_be_updated(self):
        self.client.login(
            username='testuser',
            password='TestPassword123!'
        )

        organization = Organization.objects.create(
            name='Old Company',
            code='OLD001',
        )

        response = self.client.post(
            reverse(
                'organizations:organization_update',
                args=[organization.pk]
            ),
            {
                'name': 'Updated Company',
                'code': 'NEW001',
                'timezone_name': 'Asia/Kolkata',
            }
        )

        organization.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(organization.name, 'Updated Company')
        self.assertEqual(organization.code, 'NEW001')

    def test_organization_can_be_deactivated(self):
        self.client.login(
            username='testuser',
            password='TestPassword123!'
        )

        organization = Organization.objects.create(
            name='Test Company',
            code='TEST010',
        )

        response = self.client.post(
            reverse(
                'organizations:organization_toggle_status',
                args=[organization.pk]
            )
        )

        organization.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertFalse(organization.is_active)

    def test_organization_can_be_activated(self):
        self.client.login(
            username='testuser',
            password='TestPassword123!'
        )

        organization = Organization.objects.create(
            name='Inactive Company',
            code='TEST011',
            is_active=False,
        )

        response = self.client.post(
            reverse(
                'organizations:organization_toggle_status',
                args=[organization.pk]
            )
        )

        organization.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertTrue(organization.is_active)
