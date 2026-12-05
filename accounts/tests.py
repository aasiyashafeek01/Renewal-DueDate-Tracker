from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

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
            '/',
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