from datetime import date
import hashlib
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.backends.mysql.validation import DatabaseValidation
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase

from accounts.models import User
from organizations.models import Organization
from tracker.models import Category, RenewalItem
from .models import NotificationContact, build_contact_scope_key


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
