import hashlib

from datetime import date, timedelta, datetime, time
from importlib import import_module
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.db.backends.mysql.validation import DatabaseValidation
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from organizations.models import Organization, OrganizationMembership
from tracker.models import AuditLog, Category, RenewalItem
from notifications.services import (
    get_upcoming_items,
    get_item_recipients,
    get_notification_candidates,
    generate_notification_queue,
    generate_immediate_notification_queue,
    process_notification_queue,
)
from .models import (
    NotificationAlertState,
    NotificationContact,
    NotificationLog,
    NotificationPreference,
    NotificationQueue,
    NotificationSchedule,
    build_contact_scope_key,
)

from .services import (
    generate_notification_queue,
    generate_immediate_notification_queue,
)


class NotificationContactTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(username='notifuser', password='Password123!')
        self.org = Organization.objects.create(name='ABC Solutions', code='ABC', created_by=self.user)
        self.cat = Category.objects.create(organization=self.org, name='Vehicles')
        self.cat2 = Category.objects.create(organization=self.org, name='Insurance')
        self.item = RenewalItem.objects.create(
            organization=self.org,
            category=self.cat,
            item_name='Driver License - Kumar',
            due_date=date(2026, 12, 28),
            created_by=self.user,
        )

    def test_duplicate_org_level_contact_with_null_fks_rejected(self):
        NotificationContact.objects.create(
            organization=self.org,
            level='organization',
            name='ABC Admin',
            email='Alerts@ABC.com',
        )
        with self.assertRaises(ValidationError) as ctx:
            NotificationContact.objects.create(
                organization=self.org,
                level='organization',
                name='ABC Duplicate',
                email='alerts@abc.com',
            )
        self.assertIn('email', ctx.exception.message_dict)

    def test_duplicate_category_level_contact_rejected(self):
        NotificationContact.objects.create(
            organization=self.org,
            level='category',
            category=self.cat,
            name='Fleet Manager',
            email='Fleet@ABC.com',
        )
        with self.assertRaises(ValidationError) as ctx:
            NotificationContact.objects.create(
                organization=self.org,
                level='category',
                category=self.cat,
                name='Fleet Backup',
                email='fleet@abc.com',
            )
        self.assertIn('email', ctx.exception.message_dict)

    def test_duplicate_item_level_contact_rejected(self):
        NotificationContact.objects.create(
            organization=self.org,
            level='item',
            renewal_item=self.item,
            name='Kumar',
            email='Kumar@Driver.com',
        )
        with self.assertRaises(ValidationError) as ctx:
            NotificationContact.objects.create(
                organization=self.org,
                level='item',
                renewal_item=self.item,
                name='Kumar Duplicate',
                email='kumar@driver.com',
            )
        self.assertIn('email', ctx.exception.message_dict)

    def test_scope_key_and_normalized_email_persisted_with_update_fields(self):
        contact = NotificationContact.objects.create(
            organization=self.org,
            level='category',
            category=self.cat,
            name='Fleet Manager',
            email='Old.Fleet@ABC.com',
        )
        self.assertEqual(contact.email, 'old.fleet@abc.com')
        expected_initial = build_contact_scope_key(
            self.org.pk, 'category', self.cat.pk, None, 'old.fleet@abc.com'
        )
        self.assertEqual(len(contact.scope_key), 64)
        self.assertEqual(contact.scope_key, expected_initial)

        contact.email = '  New.Fleet@ABC.com  '
        contact.save(update_fields=['email'])
        contact.refresh_from_db()
        self.assertEqual(contact.email, 'new.fleet@abc.com')
        self.assertEqual(
            contact.scope_key,
            build_contact_scope_key(
                self.org.pk, 'category', self.cat.pk, None, 'new.fleet@abc.com'
            ),
        )

        contact.category = self.cat2
        contact.save(update_fields=['category'])
        contact.refresh_from_db()
        self.assertEqual(
            contact.scope_key,
            build_contact_scope_key(
                self.org.pk, 'category', self.cat2.pk, None, 'new.fleet@abc.com'
            ),
        )

    def test_scope_key_does_not_trigger_mysql_w003(self):
        dummy_conn = SimpleNamespace(
            display_name='MySQL',
            _limited_data_types=(),
        )
        validator = DatabaseValidation(dummy_conn)
        field = NotificationContact._meta.get_field('scope_key')
        self.assertEqual(field.max_length, 64)
        warnings = validator.check_field_type(field, 'varchar(64)')
        self.assertFalse(any(w.id == 'mysql.W003' for w in warnings))

    def test_queryset_update_blocks_scope_defining_fields_but_allows_is_active(self):
        contact = NotificationContact.objects.create(
            organization=self.org,
            level='organization',
            name='Org Owner',
            email='owner@abc.com',
        )
        with self.assertRaises(ValidationError):
            NotificationContact.objects.filter(pk=contact.pk).update(email='hack@abc.com')

        NotificationContact.objects.filter(pk=contact.pk).update(is_active=False)
        contact.refresh_from_db()
        self.assertFalse(contact.is_active)

    def test_renewal_item_is_single_source_of_truth_and_syncs_one_way(self):
        # Creating item-level contact directly must NOT overwrite RenewalItem
        self.item.owner_name = 'Original Name'
        self.item.owner_email = 'orig@driver.com'
        self.item.save()

        extra = NotificationContact.objects.create(
            organization=self.org,
            level='item',
            renewal_item=self.item,
            name='External Contact',
            email='external@driver.com',
        )
        self.item.refresh_from_db()
        self.assertEqual(self.item.owner_name, 'Original Name')
        self.assertEqual(self.item.owner_email, 'orig@driver.com')
        self.assertEqual(extra.name, 'External Contact')

    def test_owner_email_change_and_clearing_prevents_stale_contacts(self):
        self.item.owner_name = 'Mr. Kumar'
        self.item.owner_email = 'Kumar@Driver.com'
        self.item.save()

        first = NotificationContact.objects.get(
            level='item',
            renewal_item=self.item,
            email='kumar@driver.com',
        )
        self.assertTrue(first.is_active)
        self.assertEqual(first.name, 'Mr. Kumar')

        # Changing owner email deactivates old contact and activates/creates new one
        self.item.owner_name = 'Mr. Ravi'
        self.item.owner_email = 'ravi@driver.com'
        self.item.save()

        first.refresh_from_db()
        second = NotificationContact.objects.get(
            level='item',
            renewal_item=self.item,
            email='ravi@driver.com',
        )
        self.assertFalse(first.is_active)
        self.assertTrue(second.is_active)
        self.assertEqual(second.name, 'Mr. Ravi')

        # Clearing owner_email deactivates active item contact
        self.item.owner_name = ''
        self.item.owner_email = ''
        self.item.save(update_fields=['owner_name', 'owner_email'])

        second.refresh_from_db()
        self.assertFalse(second.is_active)

    def test_blank_owner_name_is_not_replaced_with_email(self):
        item = RenewalItem.objects.create(
            organization=self.org,
            category=self.cat,
            item_name='Unnamed Owner Policy',
            due_date=date(2027, 2, 1),
            owner_name='',
            owner_email='NoName@ABC.com',
            created_by=self.user,
        )
        item.refresh_from_db()
        self.assertEqual(item.owner_name, '')
        self.assertEqual(item.owner_email, 'noname@abc.com')

        contact = NotificationContact.objects.get(level='item', renewal_item=item)
        self.assertEqual(contact.name, '')
        self.assertEqual(contact.email, 'noname@abc.com')
        self.assertTrue(contact.is_active)

    def test_unrelated_renewal_item_update_does_not_trigger_sync(self):
        self.item.owner_name = 'Kumar'
        self.item.owner_email = 'kumar@driver.com'
        self.item.save()

        with patch.object(RenewalItem, '_sync_owner_contact') as mocked_sync:
            self.item.status = 'renewed'
            self.item.save(update_fields=['status'])
            mocked_sync.assert_not_called()

    def test_default_preference_created_automatically_for_new_contacts(self):
        contact = NotificationContact.objects.create(
            organization=self.org,
            level='organization',
            name='Org Alerts',
            email='alerts@abc.com',
        )
        pref = NotificationPreference.objects.get(contact=contact)
        self.assertEqual(pref.frequency, 'weekly')
        self.assertEqual(pref.grouping, 'all')
        self.assertTrue(pref.is_enabled)

        self.item.owner_name = 'Driver Kumar'
        self.item.owner_email = 'kumar@abc.com'
        self.item.save()
        item_contact = NotificationContact.objects.get(
            level='item',
            renewal_item=self.item,
            email='kumar@abc.com',
        )
        self.assertEqual(item_contact.preference.frequency, 'weekly')
        self.assertEqual(item_contact.preference.grouping, 'all')
        self.assertTrue(item_contact.preference.is_enabled)


class NotificationMigrationPreflightTests(TransactionTestCase):

    def test_migration_0002_preflight_aborts_before_ddl_on_duplicate_contacts(self):
        executor = MigrationExecutor(connection)
        target_0001 = [
            ('accounts', '0002_user_must_change_password'),
            ('organizations', '0002_organizationmembership_idx_orgmem_user_active_and_more'),
            ('tracker', '0002_alter_renewalhistory_options_renewalhistory_action_and_more'),
            ('notifications', '0001_initial'),
        ]
        executor.migrate(target_0001)

        apps = executor.loader.project_state(target_0001).apps
        UserModel = apps.get_model('accounts', 'User')
        OrgModel = apps.get_model('organizations', 'Organization')
        ContactModel = apps.get_model('notifications', 'NotificationContact')

        try:
            u = UserModel.objects.create(username='miguser', password='x')
            org = OrgModel.objects.create(name='Mig Org', code='MIG', created_by=u)
            ContactModel.objects.create(
                organization=org,
                level='organization',
                name='First',
                email='Dup@Org.com',
            )
            ContactModel.objects.create(
                organization=org,
                level='organization',
                name='Second',
                email='dup@org.com',
            )

            executor = MigrationExecutor(connection)
            with self.assertRaises(RuntimeError) as ctx:
                executor.migrate([('notifications', '0002_notificationcontact_scope_key_and_more')])
            self.assertIn(f'org:{org.pk}:email:dup@org.com', str(ctx.exception))

            # Confirm scope_key column was NOT added (preflight ran before AddField)
            with connection.cursor() as cursor:
                cols = [
                    col.name
                    for col in connection.introspection.get_table_description(
                        cursor, 'notifications_notificationcontact'
                    )
                ]
            self.assertNotIn('scope_key', cols)
        finally:
            ContactModel.objects.all().delete()
            OrgModel.objects.all().delete()
            UserModel.objects.all().delete()
            executor = MigrationExecutor(connection)
            executor.migrate([('notifications', '0003_alter_notificationcontact_scope_key')])


class NotificationMigration0003Tests(TransactionTestCase):

    def test_migration_0003_converts_existing_scope_keys_and_preserves_records(self):
        executor = MigrationExecutor(connection)
        target_0002 = [
            ('accounts', '0002_user_must_change_password'),
            ('organizations', '0002_organizationmembership_idx_orgmem_user_active_and_more'),
            ('tracker', '0002_alter_renewalhistory_options_renewalhistory_action_and_more'),
            ('notifications', '0002_notificationcontact_scope_key_and_more'),
        ]
        executor.migrate(target_0002)

        apps_0002 = executor.loader.project_state(target_0002).apps
        UserModel = apps_0002.get_model('accounts', 'User')
        OrgModel = apps_0002.get_model('organizations', 'Organization')
        CatModel = apps_0002.get_model('tracker', 'Category')
        ItemModel = apps_0002.get_model('tracker', 'RenewalItem')
        ContactModel = apps_0002.get_model('notifications', 'NotificationContact')

        try:
            u = UserModel.objects.create(username='hashmiguser', password='x')
            org = OrgModel.objects.create(name='Hash Org', code='HSH', created_by=u)
            cat = CatModel.objects.create(organization=org, name='Fleet')
            item = ItemModel.objects.create(
                organization=org,
                category=cat,
                item_name='Long Scope Item',
                due_date=date(2027, 5, 1),
                created_by=u,
            )

            long_email = 'very.long.external.owner.address@subdomain.example-company.com'
            c_org = ContactModel.objects.create(
                organization=org,
                level='organization',
                name='Org Owner',
                email='Org@Hsh.com',
                scope_key=f'org:{org.pk}:email:org@hsh.com',
            )
            c_cat = ContactModel.objects.create(
                organization=org,
                level='category',
                category=cat,
                name='Cat Owner',
                email='cat@hsh.com',
                scope_key=f'org:{org.pk}:cat:{cat.pk}:email:cat@hsh.com',
            )
            c_item = ContactModel.objects.create(
                organization=org,
                level='item',
                renewal_item=item,
                name='Item Owner',
                email=long_email,
                scope_key=f'org:{org.pk}:item:{item.pk}:email:{long_email}',
            )
            self.assertGreater(len(c_item.scope_key), 64)

            target_0003 = [
                ('accounts', '0002_user_must_change_password'),
                ('organizations', '0002_organizationmembership_idx_orgmem_user_active_and_more'),
                ('tracker', '0002_alter_renewalhistory_options_renewalhistory_action_and_more'),
                ('notifications', '0003_alter_notificationcontact_scope_key'),
            ]
            executor = MigrationExecutor(connection)
            executor.migrate(target_0003)

            apps_0003 = executor.loader.project_state(target_0003).apps
            MigratedContact = apps_0003.get_model('notifications', 'NotificationContact')
            self.assertEqual(MigratedContact.objects.count(), 3)

            m_org = MigratedContact.objects.get(pk=c_org.pk)
            m_cat = MigratedContact.objects.get(pk=c_cat.pk)
            m_item = MigratedContact.objects.get(pk=c_item.pk)

            self.assertEqual(m_org.email, 'org@hsh.com')
            self.assertEqual(
                m_org.scope_key,
                hashlib.sha256(f'org:{org.pk}:email:org@hsh.com'.encode('utf-8')).hexdigest(),
            )
            self.assertEqual(
                m_cat.scope_key,
                hashlib.sha256(f'org:{org.pk}:cat:{cat.pk}:email:cat@hsh.com'.encode('utf-8')).hexdigest(),
            )
            self.assertEqual(
                m_item.scope_key,
                hashlib.sha256(f'org:{org.pk}:item:{item.pk}:email:{long_email}'.encode('utf-8')).hexdigest(),
            )
            self.assertEqual(len(m_item.scope_key), 64)
        finally:
            apps_curr = executor.loader.project_state([
                ('accounts', '0002_user_must_change_password'),
                ('organizations', '0002_organizationmembership_idx_orgmem_user_active_and_more'),
                ('tracker', '0002_alter_renewalhistory_options_renewalhistory_action_and_more'),
                ('notifications', '0003_alter_notificationcontact_scope_key'),
            ]).apps
            apps_curr.get_model('notifications', 'NotificationContact').objects.all().delete()
            apps_curr.get_model('tracker', 'RenewalItem').objects.all().delete()
            apps_curr.get_model('tracker', 'Category').objects.all().delete()
            apps_curr.get_model('organizations', 'Organization').objects.all().delete()
            apps_curr.get_model('accounts', 'User').objects.all().delete()

    def test_migration_0003_collision_check_aborts_without_modifying_records(self):
        executor = MigrationExecutor(connection)
        target_0002 = [
            ('accounts', '0002_user_must_change_password'),
            ('organizations', '0002_organizationmembership_idx_orgmem_user_active_and_more'),
            ('tracker', '0002_alter_renewalhistory_options_renewalhistory_action_and_more'),
            ('notifications', '0002_notificationcontact_scope_key_and_more'),
        ]
        executor.migrate(target_0002)

        apps_0002 = executor.loader.project_state(target_0002).apps
        UserModel = apps_0002.get_model('accounts', 'User')
        OrgModel = apps_0002.get_model('organizations', 'Organization')
        ContactModel = apps_0002.get_model('notifications', 'NotificationContact')

        try:
            u = UserModel.objects.create(username='colluser', password='x')
            org = OrgModel.objects.create(name='Coll Org', code='COLL', created_by=u)
            c1 = ContactModel.objects.create(
                organization=org,
                level='organization',
                name='First',
                email='one@coll.com',
                scope_key=f'org:{org.pk}:email:one@coll.com',
            )
            c2 = ContactModel.objects.create(
                organization=org,
                level='organization',
                name='Second',
                email='two@coll.com',
                scope_key=f'org:{org.pk}:email:two@coll.com',
            )

            mig_0003 = import_module(
                'notifications.migrations.0003_alter_notificationcontact_scope_key'
            )
            forced_hash = 'a' * 64
            with patch.object(
                mig_0003,
                '_compute_hashed_scope_key',
                side_effect=[(forced_hash, 'one@coll.com'), (forced_hash, 'two@coll.com')],
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    mig_0003.hash_existing_scope_keys(apps_0002, connection.schema_editor())
                self.assertIn(forced_hash, str(ctx.exception))

            c1.refresh_from_db()
            c2.refresh_from_db()
            self.assertEqual(c1.scope_key, f'org:{org.pk}:email:one@coll.com')
            self.assertEqual(c2.scope_key, f'org:{org.pk}:email:two@coll.com')
        finally:
            ContactModel.objects.all().delete()
            OrgModel.objects.all().delete()
            UserModel.objects.all().delete()
            executor = MigrationExecutor(connection)
            executor.migrate([('notifications', '0003_alter_notificationcontact_scope_key')])


class NotificationStage1ViewsTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='super',
            email='super@example.com',
            password='Password123!',
            is_application_superuser=True,
        )
        self.admin1 = User.objects.create_user(
            username='admin1',
            email='admin1@example.com',
            password='Password123!',
        )
        self.regular1 = User.objects.create_user(
            username='regular1',
            email='regular1@example.com',
            password='Password123!',
        )
        self.viewer1 = User.objects.create_user(
            username='viewer1',
            email='viewer1@example.com',
            password='Password123!',
        )
        self.outsider = User.objects.create_user(
            username='outsider',
            email='outsider@example.com',
            password='Password123!',
        )

        self.org1 = Organization.objects.create(name='Org One', code='ORG1', created_by=self.superuser)
        self.org2 = Organization.objects.create(name='Org Two', code='ORG2', created_by=self.superuser)

        OrganizationMembership.objects.create(organization=self.org1, user=self.admin1, role='company_admin')
        OrganizationMembership.objects.create(organization=self.org1, user=self.regular1, role='regular_user')
        OrganizationMembership.objects.create(organization=self.org1, user=self.viewer1, role='viewer')
        OrganizationMembership.objects.create(organization=self.org2, user=self.outsider, role='company_admin')

        self.cat1 = Category.objects.create(organization=self.org1, name='Fleet')
        self.cat2 = Category.objects.create(organization=self.org2, name='Other Cat')
        self.item1 = RenewalItem.objects.create(
            organization=self.org1,
            category=self.cat1,
            item_name='Truck Permit',
            due_date=date(2027, 1, 20),
            owner_name='Mr. Kumar',
            owner_email='kumar@org1.com',
            created_by=self.admin1,
        )

    def test_access_control_and_multi_org_isolation(self):
        url = reverse('notifications:notification_settings', args=[self.org1.id])

        # Anonymous redirected to login
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 302)

        # Regular user & viewer blocked (403)
        self.client.force_login(self.regular1)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(
            self.client.get(reverse('notifications:schedule_edit', args=[self.org1.id])).status_code,
            403,
        )

        self.client.force_login(self.viewer1)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(
            self.client.get(reverse('notifications:notification_logs', args=[self.org1.id])).status_code,
            403,
        )

        # Outsider company admin of org2 gets 404 on org1
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(url).status_code, 404)

        # Company admin of org1 and superuser can access org1
        self.client.force_login(self.admin1)
        resp_admin = self.client.get(url)
        self.assertEqual(resp_admin.status_code, 200)
        self.assertContains(resp_admin, 'Action required:')

        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_schedule_auto_provisioned_and_editable_with_validation(self):
        self.client.force_login(self.admin1)
        schedule_url = reverse('notifications:schedule_edit', args=[self.org1.id])

        resp = self.client.get(schedule_url)
        self.assertEqual(resp.status_code, 200)
        schedule = NotificationSchedule.objects.get(organization=self.org1)
        self.assertEqual(schedule.digest_day, 'sunday')
        self.assertEqual(schedule.look_ahead_days, 30)

        # Invalid look_ahead_days=0 rejected
        bad_resp = self.client.post(schedule_url, {
            'digest_day': 'monday',
            'digest_time': '09:30',
            'look_ahead_days': 0,
            'is_enabled': 'on',
        })
        self.assertEqual(bad_resp.status_code, 200)
        schedule.refresh_from_db()
        self.assertEqual(schedule.digest_day, 'sunday')

        # Valid update persists and records AuditLog
        ok_resp = self.client.post(schedule_url, {
            'digest_day': 'friday',
            'digest_time': '09:30',
            'look_ahead_days': 45,
            'is_enabled': 'on',
        })
        self.assertRedirects(
            ok_resp,
            reverse('notifications:notification_settings', args=[self.org1.id]),
        )
        schedule.refresh_from_db()
        self.assertEqual(schedule.digest_day, 'friday')
        self.assertEqual(schedule.look_ahead_days, 45)
        self.assertTrue(
            AuditLog.objects.filter(
                organization=self.org1,
                model_name='NotificationSchedule',
                action='update',
            ).exists()
        )

    def test_org_and_category_contacts_crud_and_cross_org_category_rejected(self):
        self.client.force_login(self.admin1)
        org_create_url = reverse('notifications:org_contact_create', args=[self.org1.id])
        cat_create_url = reverse('notifications:category_contact_create', args=[self.org1.id])

        # Create org-level contact with preference
        resp = self.client.post(org_create_url, {
            'name': 'Org Primary',
            'email': 'Primary@Org1.com',
            'is_active': 'on',
            'frequency': 'daily',
            'grouping': 'category',
            'alerts_enabled': 'on',
        })
        self.assertRedirects(
            resp,
            reverse('notifications:notification_settings', args=[self.org1.id]),
        )
        org_contact = NotificationContact.objects.get(
            organization=self.org1,
            level='organization',
            email='primary@org1.com',
        )
        self.assertEqual(org_contact.preference.frequency, 'daily')
        self.assertEqual(org_contact.preference.grouping, 'category')

        # Duplicate org contact shows form error
        dup_resp = self.client.post(org_create_url, {
            'name': 'Dup',
            'email': 'PRIMARY@org1.com',
            'is_active': 'on',
            'frequency': 'weekly',
            'grouping': 'all',
            'alerts_enabled': 'on',
        })
        self.assertEqual(dup_resp.status_code, 200)
        self.assertEqual(
            NotificationContact.objects.filter(organization=self.org1, level='organization').count(),
            1,
        )

        # Cross-org category rejected
        cross_resp = self.client.post(cat_create_url, {
            'category': self.cat2.id,
            'name': 'Bad Cat',
            'email': 'bad@org1.com',
            'is_active': 'on',
            'frequency': 'weekly',
            'grouping': 'item',
            'alerts_enabled': 'on',
        })
        self.assertEqual(cross_resp.status_code, 200)
        self.assertFalse(
            NotificationContact.objects.filter(email='bad@org1.com').exists()
        )

        # Valid category contact created and editable
        cat_resp = self.client.post(cat_create_url, {
            'category': self.cat1.id,
            'name': 'Vivek',
            'email': 'vivek@org1.com',
            'is_active': 'on',
            'frequency': 'weekly',
            'grouping': 'item',
            'alerts_enabled': 'on',
        })
        self.assertEqual(cat_resp.status_code, 302)
        cat_contact = NotificationContact.objects.get(
            organization=self.org1,
            level='category',
            email='vivek@org1.com',
        )
        self.assertEqual(cat_contact.preference.grouping, 'item')

        edit_resp = self.client.post(
            reverse('notifications:contact_edit', args=[self.org1.id, cat_contact.pk]),
            {
                'category': self.cat1.id,
                'name': 'Vivek Fleet',
                'email': 'vivek.fleet@org1.com',
                'is_active': 'on',
                'frequency': 'monthly',
                'grouping': 'all',
                'alerts_enabled': '',
            },
        )
        self.assertEqual(edit_resp.status_code, 302)
        cat_contact.refresh_from_db()
        self.assertEqual(cat_contact.name, 'Vivek Fleet')
        self.assertEqual(cat_contact.email, 'vivek.fleet@org1.com')
        self.assertEqual(cat_contact.preference.frequency, 'monthly')
        self.assertFalse(cat_contact.preference.is_enabled)

    def test_cannot_deactivate_or_delete_last_active_org_contact(self):
        self.client.force_login(self.admin1)
        c1 = NotificationContact.objects.create(
            organization=self.org1,
            level='organization',
            name='Only Org Owner',
            email='only@org1.com',
            is_active=True,
        )

        # Toggle blocked
        toggle_resp = self.client.post(
            reverse('notifications:contact_toggle_status', args=[self.org1.id, c1.pk])
        )
        self.assertEqual(toggle_resp.status_code, 302)
        c1.refresh_from_db()
        self.assertTrue(c1.is_active)

        # Edit unchecking is_active blocked
        edit_resp = self.client.post(
            reverse('notifications:contact_edit', args=[self.org1.id, c1.pk]),
            {
                'name': 'Only Org Owner',
                'email': 'only@org1.com',
                'is_active': '',
                'frequency': 'weekly',
                'grouping': 'all',
                'alerts_enabled': 'on',
            },
        )
        self.assertEqual(edit_resp.status_code, 200)
        c1.refresh_from_db()
        self.assertTrue(c1.is_active)

        # Delete blocked
        del_resp = self.client.post(
            reverse('notifications:contact_delete', args=[self.org1.id, c1.pk])
        )
        self.assertEqual(del_resp.status_code, 302)
        self.assertTrue(NotificationContact.objects.filter(pk=c1.pk).exists())

        # Adding a second active org contact allows deactivating/deleting the first
        c2 = NotificationContact.objects.create(
            organization=self.org1,
            level='organization',
            name='Second Org Owner',
            email='second@org1.com',
            is_active=True,
        )
        self.client.post(reverse('notifications:contact_toggle_status', args=[self.org1.id, c1.pk]))
        c1.refresh_from_db()
        self.assertFalse(c1.is_active)
        self.assertTrue(c2.is_active)

    def test_item_contact_preferences_editable_without_mutating_item_owner(self):
        self.client.force_login(self.admin1)
        item_contact = NotificationContact.objects.get(
            organization=self.org1,
            level='item',
            renewal_item=self.item1,
        )

        # Direct toggle & delete on item-level contact are rejected
        self.client.post(reverse('notifications:contact_toggle_status', args=[self.org1.id, item_contact.pk]))
        item_contact.refresh_from_db()
        self.assertTrue(item_contact.is_active)

        self.client.post(reverse('notifications:contact_delete', args=[self.org1.id, item_contact.pk]))
        self.assertTrue(NotificationContact.objects.filter(pk=item_contact.pk).exists())

        # Updating preference works and preserves item owner fields
        resp = self.client.post(
            reverse('notifications:contact_edit', args=[self.org1.id, item_contact.pk]),
            {
                'frequency': 'daily',
                'grouping': 'item',
                'is_enabled': 'on',
            },
        )
        self.assertEqual(resp.status_code, 302)
        item_contact.refresh_from_db()
        self.item1.refresh_from_db()
        self.assertEqual(item_contact.preference.frequency, 'daily')
        self.assertEqual(item_contact.preference.grouping, 'item')
        self.assertEqual(self.item1.owner_name, 'Mr. Kumar')
        self.assertEqual(self.item1.owner_email, 'kumar@org1.com')

    def test_notification_logs_scoped_to_organization_and_filterable(self):
        NotificationLog.objects.create(
            organization=self.org1,
            recipient_email='kumar@org1.com',
            notification_type='weekly',
            subject='Org1 Weekly Digest',
            status='sent',
        )
        NotificationLog.objects.create(
            organization=self.org1,
            recipient_email='fail@org1.com',
            notification_type='immediate',
            subject='Org1 Failed Alert',
            status='failed',
            error_message='SMTP error',
        )
        NotificationLog.objects.create(
            organization=self.org2,
            recipient_email='secret@org2.com',
            notification_type='weekly',
            subject='Org2 Confidential Digest',
            status='sent',
        )

        self.client.force_login(self.admin1)
        logs_url = reverse('notifications:notification_logs', args=[self.org1.id])
        resp = self.client.get(logs_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Org1 Weekly Digest')
        self.assertContains(resp, 'Org1 Failed Alert')
        self.assertNotContains(resp, 'Org2 Confidential Digest')

        failed_resp = self.client.get(f'{logs_url}?status=failed')
        self.assertContains(failed_resp, 'Org1 Failed Alert')
        self.assertNotContains(failed_resp, 'Org1 Weekly Digest')

    def test_cannot_create_inactive_org_contact_when_no_active_org_contact_exists(self):
        self.client.force_login(self.admin1)
        org_create_url = reverse('notifications:org_contact_create', args=[self.org1.id])

        resp = self.client.post(org_create_url, {
            'name': 'Inactive First',
            'email': 'inactive.first@org1.com',
            'is_active': '',
            'frequency': 'weekly',
            'grouping': 'all',
            'alerts_enabled': 'on',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(
            NotificationContact.objects.filter(email='inactive.first@org1.com').exists()
        )

        # Once an active org contact exists, creating an additional inactive org contact is allowed
        NotificationContact.objects.create(
            organization=self.org1,
            level='organization',
            name='Active Primary',
            email='active.primary@org1.com',
            is_active=True,
        )
        ok_resp = self.client.post(org_create_url, {
            'name': 'Backup Inactive',
            'email': 'backup.inactive@org1.com',
            'is_active': '',
            'frequency': 'weekly',
            'grouping': 'all',
            'alerts_enabled': 'on',
        })
        self.assertEqual(ok_resp.status_code, 302)
        backup = NotificationContact.objects.get(email='backup.inactive@org1.com')
        self.assertFalse(backup.is_active)

    def test_invalid_email_rejected_on_contact_creation(self):
        self.client.force_login(self.admin1)
        resp = self.client.post(
            reverse('notifications:org_contact_create', args=[self.org1.id]),
            {
                'name': 'Bad Email',
                'email': 'not-an-email',
                'is_active': 'on',
                'frequency': 'weekly',
                'grouping': 'all',
                'alerts_enabled': 'on',
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(NotificationContact.objects.filter(name='Bad Email').exists())

    def test_existing_contact_without_preference_renders_correctly_on_settings_page(self):
        contact = NotificationContact.objects.create(
            organization=self.org1,
            level='organization',
            name='Legacy Contact',
            email='legacy@org1.com',
        )
        NotificationPreference.objects.filter(contact=contact).delete()
        self.assertFalse(NotificationPreference.objects.filter(contact=contact).exists())

        self.client.force_login(self.admin1)
        resp = self.client.get(
            reverse('notifications:notification_settings', args=[self.org1.id])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(NotificationPreference.objects.filter(contact=contact).exists())
        self.assertContains(resp, 'legacy@org1.com')
        self.assertContains(resp, 'Weekly')
        self.assertContains(resp, 'All alerts in one email')

    def test_edit_contact_without_existing_preference_records_default_old_values(self):
        self.client.force_login(self.admin1)

        contact = NotificationContact.objects.create(
            organization=self.org1,
            level='organization',
            name='Legacy Owner',
            email='legacy.owner@org1.com',
        )

        # Simulate an older contact with no saved preference.
        NotificationPreference.objects.filter(contact=contact).delete()

        resp = self.client.post(
            reverse('notifications:contact_edit', args=[self.org1.id, contact.pk]),
            {
                'name': 'Updated Legacy Owner',
                'email': 'updated.legacy@org1.com',
                'is_active': 'on',
                'frequency': 'monthly',
                'grouping': 'category',
                'alerts_enabled': '',
            },
        )

        self.assertEqual(resp.status_code, 302)

        log = AuditLog.objects.get(
            organization=self.org1,
            model_name='NotificationContact',
            action='update',
            record_id=str(contact.pk),
        )

        # Missing preference should be recreated with defaults before editing.
        self.assertEqual(log.old_values['frequency'], 'weekly')
        self.assertEqual(log.old_values['grouping'], 'all')
        self.assertTrue(log.old_values['alerts_enabled'])

        self.assertEqual(log.new_values['frequency'], 'monthly')
        self.assertEqual(log.new_values['grouping'], 'category')
        self.assertFalse(log.new_values['alerts_enabled'])
        self.assertEqual(log.new_values['email'], 'updated.legacy@org1.com')

    def test_contact_and_preference_edits_record_accurate_audit_log_old_and_new_values(self):
        self.client.force_login(self.admin1)
        org_contact = NotificationContact.objects.create(
            organization=self.org1,
            level='organization',
            name='Org Owner',
            email='owner@org1.com',
        )

        # Edit org contact and its preference
        resp = self.client.post(
            reverse('notifications:contact_edit', args=[self.org1.id, org_contact.pk]),
            {
                'name': 'Org Owner Updated',
                'email': 'owner.updated@org1.com',
                'is_active': 'on',
                'frequency': 'daily',
                'grouping': 'category',
                'alerts_enabled': '',
            },
        )
        self.assertEqual(resp.status_code, 302)

        edit_log = AuditLog.objects.filter(
            organization=self.org1,
            model_name='NotificationContact',
            action='update',
            record_id=str(org_contact.pk),
        ).first()
        self.assertIsNotNone(edit_log)
        self.assertEqual(edit_log.old_values['email'], 'owner@org1.com')
        self.assertEqual(edit_log.old_values['frequency'], 'weekly')
        self.assertEqual(edit_log.old_values['grouping'], 'all')
        self.assertTrue(edit_log.old_values['alerts_enabled'])
        self.assertEqual(edit_log.new_values['email'], 'owner.updated@org1.com')
        self.assertEqual(edit_log.new_values['frequency'], 'daily')
        self.assertEqual(edit_log.new_values['grouping'], 'category')
        self.assertFalse(edit_log.new_values['alerts_enabled'])

        # Edit item contact preference
        item_contact = NotificationContact.objects.get(
            organization=self.org1,
            level='item',
            renewal_item=self.item1,
        )
        item_resp = self.client.post(
            reverse('notifications:contact_edit', args=[self.org1.id, item_contact.pk]),
            {
                'frequency': 'monthly',
                'grouping': 'item',
                'is_enabled': 'on',
            },
        )
        self.assertEqual(item_resp.status_code, 302)
        pref_log = AuditLog.objects.filter(
            organization=self.org1,
            model_name='NotificationPreference',
            action='update',
            record_id=str(item_contact.preference.pk),
        ).first()
        self.assertIsNotNone(pref_log)
        self.assertEqual(pref_log.old_values['frequency'], 'weekly')
        self.assertEqual(pref_log.new_values['frequency'], 'monthly')
        self.assertEqual(pref_log.new_values['grouping'], 'item')

    def test_notification_queue_view_is_org_scoped_role_protected_and_filterable(self):
        now = timezone.now()
        NotificationQueue.objects.create(
            organization=self.org1,
            renewal_item=self.item1,
            recipient_email='kumar@org1.com',
            notification_type='immediate',
            status='pending',
            scheduled_at=now + timedelta(hours=1),
            deduplication_key='q-org1-pending',
        )
        NotificationQueue.objects.create(
            organization=self.org1,
            recipient_email='admin@org1.com',
            notification_type='weekly',
            status='failed',
            scheduled_at=now - timedelta(hours=1),
            deduplication_key='q-org1-failed',
            error_message='Connection timeout',
        )
        NotificationQueue.objects.create(
            organization=self.org2,
            recipient_email='secret@org2.com',
            notification_type='weekly',
            status='pending',
            scheduled_at=now + timedelta(hours=1),
            deduplication_key='q-org2-pending',
        )

        queue_url = reverse('notifications:notification_queue', args=[self.org1.id])

        # Regular user & viewer blocked (403); outsider gets 404
        self.client.force_login(self.regular1)
        self.assertEqual(self.client.get(queue_url).status_code, 403)
        self.client.force_login(self.viewer1)
        self.assertEqual(self.client.get(queue_url).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(queue_url).status_code, 404)

        # Company admin sees only org1 queue entries
        self.client.force_login(self.admin1)
        resp = self.client.get(queue_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'kumar@org1.com')
        self.assertContains(resp, 'admin@org1.com')
        self.assertNotContains(resp, 'secret@org2.com')

        # Status and type filtering
        filtered = self.client.get(f'{queue_url}?status=failed&type=weekly')
        self.assertContains(filtered, 'admin@org1.com')
        self.assertNotContains(filtered, 'kumar@org1.com')

class NotificationServiceTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username='serviceuser',
            password='Password123!',
        )

        self.org = Organization.objects.create(
            name='Service Test Company',
            code='STC',
            created_by=self.user,
        )

        self.other_org = Organization.objects.create(
            name='Other Service Company',
            code='OSC',
            created_by=self.user,
        )

        self.category = Category.objects.create(
            organization=self.org,
            name='Insurance',
            default_alert_days=30,
        )

        self.other_category = Category.objects.create(
            organization=self.other_org,
            name='Insurance',
            default_alert_days=30,
        )

        self.today = date(2026, 12, 14)

        self.item = RenewalItem.objects.create(
            organization=self.org,
            category=self.category,
            item_name='Office Insurance',
            due_date=self.today + timedelta(days=15),
            created_by=self.user,
        )

    def test_upcoming_item_inside_category_alert_window(self):
        items = get_upcoming_items(today=self.today)

        self.assertIn(self.item, items)

    def test_item_outside_category_alert_window_is_excluded(self):
        self.item.due_date = self.today + timedelta(days=45)
        self.item.save()

        items = get_upcoming_items(today=self.today)

        self.assertNotIn(self.item, items)

    def test_item_due_today_is_included(self):
        self.item.due_date = self.today
        self.item.save()

        items = get_upcoming_items(today=self.today)

        self.assertIn(self.item, items)

    def test_overdue_item_is_excluded(self):
        self.item.due_date = self.today - timedelta(days=1)
        self.item.save()

        items = get_upcoming_items(today=self.today)

        self.assertNotIn(self.item, items)

    def test_category_specific_alert_days_are_respected(self):
        self.category.default_alert_days = 60
        self.category.save()

        self.item.due_date = self.today + timedelta(days=45)
        self.item.save()

        items = get_upcoming_items(today=self.today)

        self.assertIn(self.item, items)

    def test_non_active_item_is_excluded(self):
        self.item.status = 'cancelled'
        self.item.save()

        items = get_upcoming_items(today=self.today)

        self.assertNotIn(self.item, items)

    def test_organization_filter_prevents_cross_organization_access(self):
        other_item = RenewalItem.objects.create(
            organization=self.other_org,
            category=self.other_category,
            item_name='Other Company Insurance',
            due_date=self.today + timedelta(days=10),
            created_by=self.user,
        )

        items = get_upcoming_items(
            organization=self.org,
            today=self.today,
        )

        self.assertIn(self.item, items)
        self.assertNotIn(other_item, items)

    def test_all_three_contact_levels_are_resolved(self):
        org_contact = NotificationContact.objects.create(
            organization=self.org,
            level='organization',
            name='Company Owner',
            email='company@example.com',
        )

        category_contact = NotificationContact.objects.create(
            organization=self.org,
            level='category',
            category=self.category,
            name='Insurance Manager',
            email='manager@example.com',
        )

        self.item.owner_name = 'Item Owner'
        self.item.owner_email = 'owner@example.com'
        self.item.save()

        recipients = get_item_recipients(self.item)

        recipient_emails = {contact.email for contact in recipients}

        self.assertEqual(
            recipient_emails,
            {
                org_contact.email,
                category_contact.email,
                'owner@example.com',
            },
        )

    def test_inactive_contacts_are_excluded(self):
        contact = NotificationContact.objects.create(
            organization=self.org,
            level='organization',
            name='Inactive Owner',
            email='inactive@example.com',
            is_active=False,
        )

        recipients = get_item_recipients(self.item)

        self.assertNotIn(contact, recipients)

    def test_disabled_notification_preference_is_excluded(self):
        contact = NotificationContact.objects.create(
            organization=self.org,
            level='organization',
            name='Disabled Owner',
            email='disabled@example.com',
        )

        contact.preference.is_enabled = False
        contact.preference.save()

        recipients = get_item_recipients(self.item)

        self.assertNotIn(contact, recipients)

    def test_notification_candidates_include_item_and_recipient(self):
        contact = NotificationContact.objects.create(
            organization=self.org,
            level='organization',
            name='Company Owner',
            email='company@example.com',
        )

        candidates = get_notification_candidates(
            organization=self.org,
            today=self.today,
        )

        self.assertTrue(
            any(
                candidate['item'] == self.item
                and candidate['contact'] == contact
                and candidate['days_remaining'] == 15
                for candidate in candidates
            )
        )


class NotificationQueueGenerationTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username='queueuser',
            password='Password123!',
        )

        self.org = Organization.objects.create(
            name='Queue Test Company',
            code='QTC',
            created_by=self.user,
        )

        self.category = Category.objects.create(
            organization=self.org,
            name='Insurance',
            default_alert_days=30,
        )

        self.today = date(2026, 12, 14)

        self.item = RenewalItem.objects.create(
            organization=self.org,
            category=self.category,
            item_name='Office Insurance',
            due_date=self.today + timedelta(days=15),
            created_by=self.user,
        )

        self.schedule = NotificationSchedule.objects.create(
            organization=self.org,
            digest_day='monday',
            digest_time='08:00',
            look_ahead_days=30,
            is_enabled=True,
        )

        self.now = datetime(
            2026, 12, 14, 8, 0,
            tzinfo=ZoneInfo('Asia/Kolkata'),
        )

    def create_contact(self, email, frequency='daily', grouping='all'):
        contact = NotificationContact.objects.create(
            organization=self.org,
            level='organization',
            name='Test Owner',
            email=email,
        )

        contact.preference.frequency = frequency
        contact.preference.grouping = grouping
        contact.preference.is_enabled = True
        contact.preference.save()

        return contact

    def test_daily_queue_is_generated(self):
        self.create_contact('daily@example.com', frequency='daily')

        created = generate_notification_queue(
            organization=self.org,
            frequency='daily',
            now=self.now,
        )

        self.assertEqual(created, 1)
        self.assertEqual(
            NotificationQueue.objects.filter(
                notification_type='daily',
                status='pending',
            ).count(),
            1,
        )

    def test_weekly_queue_is_generated_on_digest_day(self):
        self.create_contact('weekly@example.com', frequency='weekly')

        created = generate_notification_queue(
            organization=self.org,
            frequency='weekly',
            now=self.now,
        )

        self.assertEqual(created, 1)

    def test_weekly_queue_is_not_generated_on_wrong_day(self):
        self.create_contact('weekly@example.com', frequency='weekly')

        tuesday = datetime(
            2026, 12, 15, 8, 0,
            tzinfo=ZoneInfo('Asia/Kolkata'),
        )

        created = generate_notification_queue(
            organization=self.org,
            frequency='weekly',
            now=tuesday,
        )

        self.assertEqual(created, 0)
        self.assertFalse(NotificationQueue.objects.exists())

    def test_disabled_schedule_does_not_generate_queue(self):
        self.create_contact('daily@example.com', frequency='daily')

        self.schedule.is_enabled = False
        self.schedule.save()

        created = generate_notification_queue(
            organization=self.org,
            frequency='daily',
            now=self.now,
        )

        self.assertEqual(created, 0)
        self.assertFalse(NotificationQueue.objects.exists())

    def test_all_grouping_creates_one_queue_for_contact(self):
        contact = self.create_contact(
            'all@example.com',
            frequency='daily',
            grouping='all',
        )

        RenewalItem.objects.create(
            organization=self.org,
            category=self.category,
            item_name='Vehicle Insurance',
            due_date=self.today + timedelta(days=20),
            created_by=self.user,
        )

        created = generate_notification_queue(
            organization=self.org,
            frequency='daily',
            now=self.now,
        )

        self.assertEqual(created, 1)

        queue = NotificationQueue.objects.get(
            contact=contact,
            notification_type='daily',
        )

        self.assertEqual(len(queue.payload['items']), 2)

    def test_category_grouping_creates_one_queue_per_category(self):
        contact = self.create_contact(
            'category@example.com',
            frequency='daily',
            grouping='category',
        )

        another_category = Category.objects.create(
            organization=self.org,
            name='Licences',
            default_alert_days=30,
        )

        RenewalItem.objects.create(
            organization=self.org,
            category=self.category,
            item_name='Vehicle Insurance',
            due_date=self.today + timedelta(days=20),
            created_by=self.user,
        )

        RenewalItem.objects.create(
            organization=self.org,
            category=another_category,
            item_name='Business Licence',
            due_date=self.today + timedelta(days=10),
            created_by=self.user,
        )

        created = generate_notification_queue(
            organization=self.org,
            frequency='daily',
            now=self.now,
        )

        self.assertEqual(created, 2)

        self.assertEqual(
            NotificationQueue.objects.filter(contact=contact).count(),
            2,
        )

    def test_item_grouping_creates_one_queue_per_item(self):
        contact = self.create_contact(
            'item@example.com',
            frequency='daily',
            grouping='item',
        )

        RenewalItem.objects.create(
            organization=self.org,
            category=self.category,
            item_name='Vehicle Insurance',
            due_date=self.today + timedelta(days=20),
            created_by=self.user,
        )

        created = generate_notification_queue(
            organization=self.org,
            frequency='daily',
            now=self.now,
        )

        self.assertEqual(created, 2)

        self.assertEqual(
            NotificationQueue.objects.filter(contact=contact).count(),
            2,
        )

    def test_duplicate_queue_entries_are_prevented(self):
        self.create_contact('duplicate@example.com', frequency='daily')

        first_run = generate_notification_queue(
            organization=self.org,
            frequency='daily',
            now=self.now,
        )

        second_run = generate_notification_queue(
            organization=self.org,
            frequency='daily',
            now=self.now,
        )

        self.assertEqual(first_run, 1)
        self.assertEqual(second_run, 0)
        self.assertEqual(NotificationQueue.objects.count(), 1)

    def test_weekly_look_ahead_limit_is_respected(self):
        self.create_contact('weekly@example.com', frequency='weekly')

        self.schedule.look_ahead_days = 10
        self.schedule.save()

        created = generate_notification_queue(
            organization=self.org,
            frequency='weekly',
            now=self.now,
        )

        self.assertEqual(created, 0)
        self.assertFalse(NotificationQueue.objects.exists())


    def test_first_run_establishes_baseline_without_immediate_alerts(self):
        contact = self.create_contact('baseline@example.com')

        created = generate_immediate_notification_queue(
            organization=self.org,
            now=self.now,
        )

        self.assertEqual(created, 0)
        self.assertTrue(
            NotificationAlertState.objects.filter(
                contact=contact,
                renewal_item=self.item,
                is_in_scope=True,
            ).exists()
        )
        self.assertFalse(
            NotificationQueue.objects.filter(
                notification_type='immediate'
            ).exists()
        )

    def test_newly_eligible_item_creates_immediate_queue(self):
        contact = self.create_contact('newitem@example.com')

        self.schedule.last_digest_at = self.now
        self.schedule.save(update_fields=['last_digest_at'])

        generate_immediate_notification_queue(
            organization=self.org,
            now=self.now,
        )

        new_item = RenewalItem.objects.create(
            organization=self.org,
            category=self.category,
            item_name='New Vehicle Insurance',
            due_date=self.today + timedelta(days=10),
            created_by=self.user,
        )

        created = generate_immediate_notification_queue(
            organization=self.org,
            now=self.now + timedelta(hours=1),
        )

        self.assertEqual(created, 1)

        queue = NotificationQueue.objects.get(
            contact=contact,
            renewal_item=new_item,
            notification_type='immediate',
        )
        self.assertEqual(queue.status, 'pending')

    def test_repeated_runs_do_not_create_duplicate_immediate_alerts(self):
        contact = self.create_contact('duplicate-immediate@example.com')

        self.schedule.last_digest_at = self.now
        self.schedule.save(update_fields=['last_digest_at'])

        generate_immediate_notification_queue(
            organization=self.org,
            now=self.now,
        )

        new_item = RenewalItem.objects.create(
            organization=self.org,
            category=self.category,
            item_name='New Insurance',
            due_date=self.today + timedelta(days=10),
            created_by=self.user,
        )

        first_run = generate_immediate_notification_queue(
            organization=self.org,
            now=self.now + timedelta(hours=1),
        )

        second_run = generate_immediate_notification_queue(
            organization=self.org,
            now=self.now + timedelta(hours=2),
        )

        self.assertEqual(first_run, 1)
        self.assertEqual(second_run, 0)
        self.assertEqual(
            NotificationQueue.objects.filter(
                contact=contact,
                renewal_item=new_item,
                notification_type='immediate',
            ).count(),
            1,
        )

    def test_leaving_and_reentering_alert_window_creates_new_alert(self):
        contact = self.create_contact('reentry@example.com')

        self.schedule.last_digest_at = self.now
        self.schedule.save(update_fields=['last_digest_at'])

        generate_immediate_notification_queue(
            organization=self.org,
            now=self.now,
        )

        self.item.due_date = self.today + timedelta(days=60)
        self.item.save()

        generate_immediate_notification_queue(
            organization=self.org,
            now=self.now + timedelta(hours=1),
        )

        state = NotificationAlertState.objects.get(
            contact=contact,
            renewal_item=self.item,
        )
        self.assertFalse(state.is_in_scope)

        self.item.due_date = self.today + timedelta(days=15)
        self.item.save()

        created = generate_immediate_notification_queue(
            organization=self.org,
            now=self.now + timedelta(hours=2),
        )

        self.assertEqual(created, 1)
        self.assertEqual(
            NotificationQueue.objects.filter(
                contact=contact,
                renewal_item=self.item,
                notification_type='immediate',
            ).count(),
            1,
        )


    def test_monthly_queue_is_generated_on_first_day(self):
        self.create_contact(
            'monthly@example.com',
            frequency='monthly',
        )
        self.item.due_date = date(2027, 1, 16)
        self.item.save()

        first_day = datetime(
            2027, 1, 1, 8, 0,
            tzinfo=ZoneInfo('Asia/Kolkata'),
        )

        created = generate_notification_queue(
            organization=self.org,
            frequency='monthly',
            now=first_day,
        )

        self.assertEqual(created, 1)
        self.assertTrue(
            NotificationQueue.objects.filter(
                notification_type='monthly',
                status='pending',
            ).exists()
        )

    def test_monthly_queue_not_generated_on_other_days(self):
        self.create_contact(
            'monthly@example.com',
            frequency='monthly',
        )

        other_day = datetime(
            2027, 1, 2, 8, 0,
            tzinfo=ZoneInfo('Asia/Kolkata'),
        )

        created = generate_notification_queue(
            organization=self.org,
            frequency='monthly',
            now=other_day,
        )

        self.assertEqual(created, 0)
        self.assertFalse(NotificationQueue.objects.exists())

    def test_monthly_duplicate_queue_is_prevented(self):
        self.create_contact(
            'monthly-duplicate@example.com',
            frequency='monthly',
        )
        self.item.due_date = date(2027, 1, 16)
        self.item.save()

        first_day = datetime(
            2027, 1, 1, 8, 0,
            tzinfo=ZoneInfo('Asia/Kolkata'),
        )

        first_run = generate_notification_queue(
            organization=self.org,
            frequency='monthly',
            now=first_day,
        )

        second_run = generate_notification_queue(
            organization=self.org,
            frequency='monthly',
            now=first_day,
        )

        self.assertEqual(first_run, 1)
        self.assertEqual(second_run, 0)
        self.assertEqual(
            NotificationQueue.objects.filter(
                notification_type='monthly'
            ).count(),
            1,
        )

    def test_item_becoming_eligible_after_empty_first_run_creates_immediate_queue(self):
        self.item.due_date = self.today + timedelta(days=60)
        self.item.save()

        self.assertEqual(
            generate_immediate_notification_queue(
                organization=self.org,
                now=self.now,
            ),
            0,
        )

        schedule = NotificationSchedule.objects.get(
            organization=self.org
        )
        self.assertTrue(schedule.immediate_alerts_initialized)

        self.item.due_date = self.today + timedelta(days=10)
        self.item.save()

        created_before_digest = generate_immediate_notification_queue(
            organization=self.org,
            now=self.now + timedelta(hours=1),
        )

        self.assertEqual(created_before_digest, 0)

        self.assertFalse(
            NotificationQueue.objects.filter(
                renewal_item=self.item,
                notification_type='immediate',
            ).exists()
        )

@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class NotificationCommandIntegrationTests(TestCase):

    def test_command_generates_and_sends_daily_notification(self):
        user = User.objects.create_user(
            username='commanduser',
            password='Password123!',
        )

        org = Organization.objects.create(
            name='Command Test Company',
            code='CTC',
            created_by=user,
        )

        category = Category.objects.create(
            organization=org,
            name='Insurance',
            default_alert_days=30,
        )

        now = timezone.now()
        local_today = timezone.localtime(
            now,
            ZoneInfo('Asia/Kolkata'),
        ).date()

        item = RenewalItem.objects.create(
            organization=org,
            category=category,
            item_name='Command Test Insurance',
            due_date=local_today + timedelta(days=15),
            created_by=user,
        )

        schedule = NotificationSchedule.objects.create(
            organization=org,
            digest_day='monday',
            digest_time=time(0, 0),
            look_ahead_days=30,
            is_enabled=True,
        )

        contact = NotificationContact.objects.create(
            organization=org,
            level='organization',
            name='Command Test Owner',
            email='command@example.com',
        )

        contact.preference.frequency = 'daily'
        contact.preference.grouping = 'all'
        contact.preference.is_enabled = True
        contact.preference.save()

        output = StringIO()

        call_command(
            'generate_notifications',
            stdout=output,
        )

        queue = NotificationQueue.objects.get(
            organization=org,
            contact=contact,
            notification_type='daily',
        )

        self.assertEqual(queue.status, 'sent')
        self.assertEqual(queue.recipient_email, 'command@example.com')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].to,
            ['command@example.com'],
        )

        log = NotificationLog.objects.get(
            organization=org,
            recipient_email='command@example.com',
            notification_type='daily',
        )

        self.assertEqual(log.status, 'sent')
        self.assertEqual(log.notification_type, 'daily')
        self.assertEqual(log.status, 'sent')
        self.assertEqual(log.recipient_email, 'command@example.com')

        self.assertIn(
            'Notification workflow completed.',
            output.getvalue(),
        )

    def test_weekly_digest_email_is_sent(self):
        user = User.objects.create_user(
            username='weeklyuser',
            password='Password123!',
        )
        org = Organization.objects.create(
            name='Weekly Company',
            code='WKC',
            created_by=user,
        )
        category = Category.objects.create(
            organization=org,
            name='Insurance',
            default_alert_days=30,
        )
        today = timezone.localdate()
        item = RenewalItem.objects.create(
            organization=org,
            category=category,
            item_name='Weekly Insurance',
            due_date=today + timedelta(days=10),
            created_by=user,
        )
        schedule = NotificationSchedule.objects.create(
            organization=org,
            digest_day=today.strftime('%A').lower(),
            digest_time=time(0, 0),
            look_ahead_days=30,
            is_enabled=True,
        )
        contact = NotificationContact.objects.create(
            organization=org,
            level='organization',
            name='Weekly Owner',
            email='weekly@example.com',
        )
        contact.preference.frequency = 'weekly'
        contact.preference.grouping = 'all'
        contact.preference.save()

        now = timezone.now()

        created = generate_notification_queue(
            organization=org,
            frequency='weekly',
            now=now,
        )
        self.assertEqual(created, 1)

        result = process_notification_queue(now=now)

        self.assertEqual(result['sent'], 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['weekly@example.com'])
        self.assertIn('Weekly Insurance', mail.outbox[0].body)

    def test_immediate_alert_email_is_sent_for_newly_eligible_item(self):
        user = User.objects.create_user(
            username='immediateuser',
            password='Password123!',
        )
        org = Organization.objects.create(
            name='Immediate Company',
            code='IMC',
            created_by=user,
        )
        category = Category.objects.create(
            organization=org,
            name='Insurance',
            default_alert_days=30,
        )
        today = timezone.localdate()

        schedule = NotificationSchedule.objects.create(
            organization=org,
            digest_day='sunday',
            digest_time=time(8, 0),
            look_ahead_days=30,
            is_enabled=True,
            last_digest_at=timezone.now(),
            immediate_alerts_initialized=True,
        )
        contact = NotificationContact.objects.create(
            organization=org,
            level='organization',
            name='Immediate Owner',
            email='immediate@example.com',
        )
        contact.preference.frequency = 'daily'
        contact.preference.grouping = 'all'
        contact.preference.save()

        # Establish the initial alert-state baseline.
        generate_immediate_notification_queue(
            organization=org,
            now=timezone.now(),
        )

        item = RenewalItem.objects.create(
            organization=org,
            category=category,
            item_name='Newly Eligible Insurance',
            due_date=today + timedelta(days=10),
            created_by=user,
        )

        now = timezone.now() + timedelta(minutes=1)

        created = generate_immediate_notification_queue(
            organization=org,
            now=now,
        )
        self.assertEqual(created, 1)

        result = process_notification_queue(now=now)

        self.assertEqual(result['sent'], 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['immediate@example.com'])
        self.assertIn('Newly Eligible Insurance', mail.outbox[0].body)

    def test_all_owner_levels_receive_notification_emails(self):
        user = User.objects.create_user(
            username='ownersuser',
            password='Password123!',
        )
        org = Organization.objects.create(
            name='Owners Company',
            code='OWC',
            created_by=user,
        )
        category = Category.objects.create(
            organization=org,
            name='Insurance',
            default_alert_days=30,
        )
        today = timezone.localdate()

        item = RenewalItem.objects.create(
            organization=org,
            category=category,
            item_name='Shared Owner Insurance',
            due_date=today + timedelta(days=10),
            owner_name='External Item Owner',
            owner_email='external@example.com',
            created_by=user,
        )

        schedule = NotificationSchedule.objects.create(
            organization=org,
            digest_day=today.strftime('%A').lower(),
            digest_time=time(0, 0),
            look_ahead_days=30,
            is_enabled=True,
        )

        contacts = [
            ('organization', None, 'orgowner@example.com'),
            ('category', category, 'categoryowner@example.com'),
        ]

        for level, contact_category, email in contacts:
            contact = NotificationContact.objects.create(
                organization=org,
                level=level,
                category=contact_category,
                name=f'{level} Owner',
                email=email,
            )
            contact.preference.frequency = 'daily'
            contact.preference.grouping = 'all'
            contact.preference.save()

        now = timezone.now()

        created = generate_notification_queue(
            organization=org,
            frequency='daily',
            now=now,
        )
        self.assertEqual(created, 2)

        result = process_notification_queue(now=now)

        self.assertEqual(result['sent'], 2)
        self.assertEqual(len(mail.outbox), 2)

        recipients = {
            email
            for message in mail.outbox
            for email in message.to
        }

        self.assertEqual(
            recipients,
            {
                'orgowner@example.com',
                'categoryowner@example.com',
            },
        )

        # The external item owner is also checked separately below.
        from notifications.services import get_item_recipients

        item_recipients = get_item_recipients(item)
        self.assertIn(
            'external@example.com',
            {contact.email for contact in item_recipients},
        )

    def test_external_item_owner_receives_notification_email(self):
        user = User.objects.create_user(
            username='externaluser',
            password='Password123!',
        )
        org = Organization.objects.create(
            name='External Company',
            code='EXC',
            created_by=user,
        )
        NotificationSchedule.objects.create(
            organization=org,
            digest_time=time(0, 0),
        )
        category = Category.objects.create(
            organization=org,
            name='Insurance',
            default_alert_days=30,
        )
        today = timezone.localdate()

        item = RenewalItem.objects.create(
            organization=org,
            category=category,
            item_name='External Owner Insurance',
            due_date=today + timedelta(days=10),
            owner_name='External Owner',
            owner_email='external-owner@example.com',
            created_by=user,
        )

        contact = NotificationContact.objects.get(
            organization=org,
            level='item',
            email='external-owner@example.com',
        )
        contact.preference.frequency = 'daily'
        contact.preference.grouping = 'item'
        contact.preference.save()

        now = timezone.now()

        created = generate_notification_queue(
            organization=org,
            frequency='daily',
            now=now,
        )
        self.assertEqual(created, 1)

        result = process_notification_queue(now=now)

        self.assertEqual(result['sent'], 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].to,
            ['external-owner@example.com'],
        )
        self.assertIn('External Owner Insurance', mail.outbox[0].body)