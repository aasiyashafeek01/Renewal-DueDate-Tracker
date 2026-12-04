from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError
from django.test import TestCase

from .models import User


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
            mobile_number='9876543210',
        )
        conflicting = User(
            username='E-001',
            email='other@example.com',
        )
        conflicting.set_password('Password123!')
        with self.assertRaises(ValidationError) as ctx:
            conflicting.full_clean()
        self.assertIn('username', ctx.exception.message_dict)

    def test_identifier_backend_authenticates_all_identifiers(self):
        user = User.objects.create_user(
            username='jdoe',
            password='Password123!',
            email='Jane.Doe@Example.com',
            user_id='EMP-42',
            mobile_number='9988776655',
            must_change_password=True,
        )
        self.assertEqual(authenticate(username='jdoe', password='Password123!'), user)
        self.assertEqual(authenticate(username='jane.doe@example.com', password='Password123!'), user)
        self.assertEqual(authenticate(username='emp-42', password='Password123!'), user)
        self.assertEqual(authenticate(username=' 9988776655 ', password='Password123!'), user)
        self.assertIsNone(authenticate(username='emp-42', password='wrong'))
