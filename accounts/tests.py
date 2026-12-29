from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.core import mail

from organizations.models import Organization, OrganizationMembership, MembershipCategoryPermission
from tracker.models import Category

from .models import User
from .phone_utils import normalize_mobile_number


class UserAndAuthTests(TestCase):

    def test_blank_optional_identifiers_normalize_to_none(self):
        u1 = User.objects.create_user(
            username='user1',
            password='Password123!',
            email='',
            user_id='',
            mobile_number='',
        )
        u2 = User.objects.create_user(
            username='user2',
            password='Password123!',
            email='   ',
            user_id='  ',
            mobile_number=' ',
        )

        self.assertIsNone(u1.email)
        self.assertIsNone(u1.user_id)
        self.assertIsNone(u1.mobile_number)
        self.assertIsNone(u2.email)
        self.assertIsNone(u2.user_id)
        self.assertIsNone(u2.mobile_number)
        self.assertFalse(u1.must_change_password)

    def test_cross_field_identifier_collision_rejected_by_clean(self):
        User.objects.create_user(
            username='emp01',
            password='Password123!',
            email='emp01@example.com',
            user_id='E-001',
            mobile_number='+919876543210',
        )

        conflicting = User(
            username='E-001',
            email='other@example.com',
        )
        conflicting.set_password('Password123!')

        with self.assertRaises(ValidationError) as ctx:
            conflicting.full_clean()

        self.assertIn('username', ctx.exception.message_dict)

    def test_phone_number_normalization(self):
        self.assertEqual(
            normalize_mobile_number('+91 98765 43210'),
            '+919876543210',
        )
        self.assertEqual(
            normalize_mobile_number('+44 7911 123456'),
            '+447911123456',
        )

    def test_phone_number_without_country_code_rejected(self):
        with self.assertRaises(ValidationError):
            normalize_mobile_number('9876543210')

    def test_invalid_phone_number_rejected(self):
        with self.assertRaises(ValidationError):
            normalize_mobile_number('+999123456789')

    def test_identifier_backend_authenticates_all_identifiers(self):
        user = User.objects.create_user(
            username='jdoe',
            password='Password123!',
            email='Jane.Doe@Example.com',
            user_id='EMP-42',
            mobile_number='+919988776655',
            must_change_password=True,
        )

        self.assertEqual(
            authenticate(username='jdoe', password='Password123!'),
            user,
        )
        self.assertEqual(
            authenticate(
                username='jane.doe@example.com',
                password='Password123!',
            ),
            user,
        )
        self.assertEqual(
            authenticate(username='emp-42', password='Password123!'),
            user,
        )
        self.assertEqual(
            authenticate(
                username='+91 99887 76655',
                password='Password123!',
            ),
            user,
        )
        self.assertIsNone(
            authenticate(username='emp-42', password='wrong')
        )


class AuthenticationViewTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='InitialPassword123!',
        )

    def test_login_page_loads(self):
        response = self.client.get(reverse('accounts:login'))

        self.assertEqual(response.status_code, 200)

    def test_successful_login_redirects_to_home(self):
        response = self.client.post(
            reverse('accounts:login'),
            {
                'username': 'test@example.com',
                'password': 'InitialPassword123!',
            },
        )

        self.assertRedirects(
            response,
            '/dashboard/',
            fetch_redirect_response=False,
        )

    def test_login_with_invalid_password_is_rejected(self):
        response = self.client.post(
            reverse('accounts:login'),
            {
                'username': 'test@example.com',
                'password': 'WrongPassword123!',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['user'].is_authenticated)

    def test_user_must_change_password_after_login(self):
        self.user.must_change_password = True
        self.user.save(update_fields=['must_change_password'])

        response = self.client.post(
            reverse('accounts:login'),
            {
                'username': 'test@example.com',
                'password': 'InitialPassword123!',
            },
        )

        self.assertRedirects(
            response,
            reverse('accounts:password_change'),
            fetch_redirect_response=False,
        )

    def test_password_change_clears_flag_and_preserves_session(self):
        self.user.must_change_password = True
        self.user.save(update_fields=['must_change_password'])

        self.client.force_login(self.user)

        new_password = 'Saffron!Orbit_83Quartz'

        response = self.client.post(
            reverse('accounts:password_change'),
            {
                'old_password': 'InitialPassword123!',
                'new_password1': new_password,
                'new_password2': new_password,
            },
        )

        self.assertRedirects(
            response,
            reverse('accounts:login'),
        )

        self.user.refresh_from_db()

        self.assertFalse(self.user.must_change_password)
        self.assertTrue(self.user.check_password(new_password))
        self.assertIn('_auth_user_id', self.client.session)

    def test_password_change_required_blocks_other_pages(self):
        self.user.must_change_password = True
        self.user.save(update_fields=['must_change_password'])

        self.client.force_login(self.user)

        response = self.client.get('/admin/')

        self.assertRedirects(
            response,
            reverse('accounts:password_change'),
            fetch_redirect_response=False,
        )

    def test_logout_redirects_to_application_login(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse('accounts:logout'))

        self.assertRedirects(
            response,
            reverse('accounts:login'),
            fetch_redirect_response=False,
        )


class UserManagementViewTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='appadmin',
            email='appadmin@example.com',
            password='AdminPassword123!',
            is_application_superuser=True,
        )

        self.org1 = Organization.objects.create(
            name='Company One',
            code='COMP1',
        )

        self.org2 = Organization.objects.create(
            name='Company Two',
            code='COMP2',
        )

        self.company_admin = User.objects.create_user(
            username='companyadmin',
            email='companyadmin@example.com',
            password='AdminPassword123!',
        )

        OrganizationMembership.objects.create(
            user=self.company_admin,
            organization=self.org1,
            role='company_admin',
        )

        self.regular_user = User.objects.create_user(
            username='regularuser',
            email='regular@example.com',
            password='UserPassword123!',
        )

        OrganizationMembership.objects.create(
            user=self.regular_user,
            organization=self.org1,
            role='regular_user',
        )

    def user_data(self, organization, role):
        return {
            'first_name': 'New',
            'last_name': 'Employee',
            'email': 'newemployee@example.com',
            'user_id': 'EMP100',
            'mobile_number': '',
            'organization': organization.pk,
            'role': role,
        }

    def test_superuser_can_create_company_admin(self):
        self.client.force_login(self.superuser)

        response = self.client.post(
            reverse('accounts:user_create'),
            self.user_data(self.org1, 'company_admin'),
        )

        self.assertRedirects(
            response,
            reverse('accounts:user_create'),
            fetch_redirect_response=False,
        )

        new_user = User.objects.get(email='newemployee@example.com')

        self.assertTrue(new_user.must_change_password)

        membership = OrganizationMembership.objects.get(
            user=new_user,
            organization=self.org1,
        )
        self.assertEqual(membership.role, 'company_admin')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].to,
            ['newemployee@example.com'],
        )

        temporary_password = mail.outbox[0].body.split(
            'Temporary password: '
        )[1].splitlines()[0]

        self.assertTrue(new_user.check_password(temporary_password))

    def test_company_admin_can_create_regular_user(self):
        self.client.force_login(self.company_admin)

        data = self.user_data(self.org1, 'regular_user')
        data['access_scope'] = 'all'

        response = self.client.post(
            reverse('accounts:user_create'),
            data,
        )

        self.assertRedirects(
            response,
            reverse('accounts:user_create'),
            fetch_redirect_response=False,
        )

        new_user = User.objects.get(email='newemployee@example.com')

        membership = OrganizationMembership.objects.get(user=new_user)

        self.assertEqual(membership.organization, self.org1)
        self.assertEqual(membership.role, 'regular_user')
        self.assertTrue(membership.has_all_categories)

    def test_company_admin_can_create_regular_user_with_selected_category(self):
        cat1 = Category.objects.create(organization=self.org1, name='Insurance')
        Category.objects.create(organization=self.org1, name='Software')

        self.client.force_login(self.company_admin)

        data = self.user_data(self.org1, 'regular_user')
        data['access_scope'] = 'selected'
        data['categories'] = [cat1.pk]

        response = self.client.post(
            reverse('accounts:user_create'),
            data,
        )

        self.assertRedirects(
            response,
            reverse('accounts:user_create'),
            fetch_redirect_response=False,
        )

        new_user = User.objects.get(email='newemployee@example.com')
        membership = OrganizationMembership.objects.get(user=new_user, organization=self.org1)
        self.assertFalse(membership.has_all_categories)
        self.assertQuerySetEqual(
            membership.category_permissions.values_list('category_id', flat=True),
            [cat1.pk],
        )

    def test_missing_or_invalid_access_scope_rejected_on_user_create(self):
        self.client.force_login(self.company_admin)

        for bad_scope in (None, '', 'invalid_scope'):
            data = self.user_data(self.org1, 'regular_user')
            if bad_scope is not None:
                data['access_scope'] = bad_scope
            response = self.client.post(
                reverse('accounts:user_create'),
                data,
            )
            self.assertEqual(response.status_code, 200)
            self.assertIn('access_scope', response.context['form'].errors)
            self.assertFalse(
                User.objects.filter(email='newemployee@example.com').exists()
            )

    def test_cannot_assign_other_organization_category_on_user_create(self):
        other_cat = Category.objects.create(organization=self.org2, name='Other Org Cat')
        self.client.force_login(self.company_admin)

        data = self.user_data(self.org1, 'regular_user')
        data['access_scope'] = 'selected'
        data['categories'] = [other_cat.pk]

        response = self.client.post(
            reverse('accounts:user_create'),
            data,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn('categories', response.context['form'].errors)
        self.assertFalse(
            User.objects.filter(email='newemployee@example.com').exists()
        )

    def test_regular_user_cannot_access_user_creation(self):
        self.client.force_login(self.regular_user)

        response = self.client.get(reverse('accounts:user_create'))

        self.assertEqual(response.status_code, 403)

    def test_company_admin_cannot_create_user_in_unmanaged_organization(self):
        self.client.force_login(self.company_admin)

        response = self.client.post(
            reverse('accounts:user_create'),
            self.user_data(self.org2, 'regular_user'),
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            User.objects.filter(email='newemployee@example.com').exists()
        )

    def test_superuser_cannot_create_regular_user_directly(self):
        self.client.force_login(self.superuser)

        response = self.client.post(
            reverse('accounts:user_create'),
            self.user_data(self.org1, 'regular_user'),
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            User.objects.filter(email='newemployee@example.com').exists()
        )


class ExistingUserMembershipTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='appadmin',
            email='appadmin@example.com',
            password='AdminPassword123!',
            is_application_superuser=True,
        )

        self.org1 = Organization.objects.create(
            name='Company One',
            code='COMP1',
        )
        self.org2 = Organization.objects.create(
            name='Company Two',
            code='COMP2',
        )

        self.company_admin = User.objects.create_user(
            username='companyadmin',
            email='companyadmin@example.com',
            password='AdminPassword123!',
        )

        OrganizationMembership.objects.create(
            user=self.company_admin,
            organization=self.org1,
            role='company_admin',
        )
        OrganizationMembership.objects.create(
            user=self.company_admin,
            organization=self.org2,
            role='company_admin',
        )

        self.existing_user = User.objects.create_user(
            username='existinguser',
            email='existing@example.com',
            user_id='EXIST001',
            mobile_number='+919876543210',
            password='UserPassword123!',
            first_name='Existing',
            last_name='Employee',
        )

        self.category1 = Category.objects.create(
            organization=self.org2,
            name='Software',
        )

        self.category2 = Category.objects.create(
            organization=self.org2,
            name='Insurance',
        )

        OrganizationMembership.objects.create(
            user=self.existing_user,
            organization=self.org1,
            role='regular_user',
        )

    def test_superuser_can_add_existing_user_to_another_organization(self):
        self.client.force_login(self.superuser)

        response = self.client.post(
            reverse('accounts:user_add_membership'),
            {'action': 'lookup', 'user_id': 'EXIST001'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'existing@example.com')
        self.assertContains(response, 'Existing Employee')

        response = self.client.post(
            reverse('accounts:user_add_membership'),
            {
                'action': 'add',
                'user_id': 'EXIST001',
                'organization': self.org2.pk,
                'role': 'company_admin',
            },
        )

        self.assertRedirects(
            response,
            reverse('accounts:user_add_membership'),
        )

        self.assertTrue(
            OrganizationMembership.objects.filter(
                user=self.existing_user,
                organization=self.org2,
                role='company_admin',
                is_active=True,
            ).exists()
        )

    def test_company_admin_can_add_existing_user_to_managed_organization(self):
        self.client.force_login(self.company_admin)

        response = self.client.post(
            reverse('accounts:user_add_membership'),
            {'action': 'lookup', 'user_id': 'EXIST001'},
        )

        self.assertEqual(response.status_code, 200)

        response = self.client.post(
            reverse('accounts:user_add_membership'),
            {
                'action': 'add',
                'user_id': 'EXIST001',
                'organization': self.org2.pk,
                'role': 'viewer',
                'access_scope': 'selected',
                'categories': [self.category1.pk],
            }
        )

        self.assertRedirects(
            response,
            reverse('accounts:user_add_membership'),
        )

        self.assertTrue(
            OrganizationMembership.objects.filter(
                user=self.existing_user,
                organization=self.org2,
                role='viewer',
                is_active=True,
            ).exists()
        )

        membership = OrganizationMembership.objects.get(
            user=self.existing_user,
            organization=self.org2,
        )

        self.assertFalse(membership.has_all_categories)

        self.assertQuerySetEqual(
            membership.category_permissions.order_by('category_id').values_list(
                'category_id', flat=True
            ),
            [self.category1.pk],
        )

    def test_duplicate_membership_is_rejected(self):
        self.client.force_login(self.company_admin)

        self.client.post(
            reverse('accounts:user_add_membership'),
            {'action': 'lookup', 'user_id': 'EXIST001'},
        )

        response = self.client.post(
            reverse('accounts:user_add_membership'),
            {
                'action': 'add',
                'user_id': 'EXIST001',
                'organization': self.org1.pk,
                'role': 'viewer',
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            OrganizationMembership.objects.filter(
                user=self.existing_user,
                organization=self.org1,
            ).count(),
            1,
        )

    def test_inactive_membership_is_reactivated(self):
        membership = OrganizationMembership.objects.get(
            user=self.existing_user,
            organization=self.org1,
        )

        # Add an old permission to verify it gets replaced.
        old_category = Category.objects.create(
            organization=self.org1,
            name='Old Category',
        )

        membership.has_all_categories = False
        membership.save(update_fields=['has_all_categories'])

        MembershipCategoryPermission.objects.create(
            membership=membership,
            category=old_category,
            granted_by=self.company_admin,
        )

        membership.is_active = False
        membership.save(update_fields=['is_active'])

        self.client.force_login(self.company_admin)

        response = self.client.post(
            reverse('accounts:user_add_membership'),
            {
                'action': 'add',
                'user_id': 'EXIST001',
                'organization': self.org1.pk,
                'role': 'viewer',
                'access_scope': 'selected',
                'categories': [old_category.pk],
            },
        )

        self.assertRedirects(
            response,
            reverse('accounts:user_add_membership'),
        )

        membership.refresh_from_db()

        self.assertTrue(membership.is_active)
        self.assertEqual(membership.role, 'viewer')
        self.assertFalse(membership.has_all_categories)

        self.assertEqual(
            membership.category_permissions.count(),
            1,
        )

    def test_regular_user_cannot_add_memberships(self):
        self.client.force_login(self.existing_user)

        response = self.client.get(
            reverse('accounts:user_add_membership')
        )

        self.assertEqual(response.status_code, 403)

    def test_existing_user_can_be_granted_all_categories(self):
        self.client.force_login(self.company_admin)

        response = self.client.post(
            reverse('accounts:user_add_membership'),
            {
                'action': 'add',
                'user_id': 'EXIST001',
                'organization': self.org2.pk,
                'role': 'regular_user',
                'access_scope': 'all',
            },
        )

        self.assertRedirects(
            response,
            reverse('accounts:user_add_membership'),
        )

        membership = OrganizationMembership.objects.get(
            user=self.existing_user,
            organization=self.org2,
        )

        self.assertTrue(membership.has_all_categories)
        self.assertEqual(membership.category_permissions.count(), 0)

    def test_existing_user_missing_or_invalid_access_scope_rejected(self):
        self.client.force_login(self.company_admin)

        for bad_scope in (None, '', 'bogus'):
            payload = {
                'action': 'add',
                'user_id': 'EXIST001',
                'organization': self.org2.pk,
                'role': 'viewer',
            }
            if bad_scope is not None:
                payload['access_scope'] = bad_scope

            response = self.client.post(
                reverse('accounts:user_add_membership'),
                payload,
            )

            self.assertEqual(response.status_code, 200)
            self.assertFalse(
                OrganizationMembership.objects.filter(
                    user=self.existing_user,
                    organization=self.org2,
                ).exists()
            )

    def test_existing_user_cannot_be_assigned_category_from_another_org(self):
        org1_cat = Category.objects.create(organization=self.org1, name='Org1 Only')
        self.client.force_login(self.company_admin)

        response = self.client.post(
            reverse('accounts:user_add_membership'),
            {
                'action': 'add',
                'user_id': 'EXIST001',
                'organization': self.org2.pk,
                'role': 'regular_user',
                'access_scope': 'selected',
                'categories': [org1_cat.pk],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            OrganizationMembership.objects.filter(
                user=self.existing_user,
                organization=self.org2,
            ).exists()
        )