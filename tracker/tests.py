from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from organizations.models import Organization, OrganizationMembership
from accounts.models import User
from organizations.models import Organization
from .models import AuditLog, Category, RenewalHistory, RenewalItem


class TrackerModelTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(username='admin1', password='Password123!')
        self.org1 = Organization.objects.create(name='Org One', code='ORG1', created_by=self.user)
        self.org2 = Organization.objects.create(name='Org Two', code='ORG2', created_by=self.user)
        self.cat1 = Category.objects.create(organization=self.org1, name='Insurance')
        self.cat2 = Category.objects.create(organization=self.org2, name='Licenses')

    def test_cross_org_category_rejected_on_save(self):
        with self.assertRaises(ValidationError) as ctx:
            RenewalItem.objects.create(
                organization=self.org1,
                category=self.cat2,
                item_name='Fleet Policy',
                due_date=date(2027, 1, 15),
                created_by=self.user,
            )
        self.assertIn('category', ctx.exception.message_dict)

    def test_negative_renewal_cost_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            RenewalItem.objects.create(
                organization=self.org1,
                category=self.cat1,
                item_name='Bad Cost Item',
                due_date=date(2027, 1, 15),
                renewal_cost=Decimal('-10.00'),
                created_by=self.user,
            )
        self.assertIn('renewal_cost', ctx.exception.message_dict)

    def test_renewal_history_snapshots_renew_edit_delete(self):
        item = RenewalItem.objects.create(
            organization=self.org1,
            category=self.cat1,
            item_name='Office Fire Policy',
            reference_number='POL-99',
            issue_date=date(2026, 1, 1),
            due_date=date(2026, 12, 31),
            issuing_authority='National Insurance',
            description='Annual fire cover',
            owner_name='Riya',
            owner_email='riya@org1.com',
            renewal_cost=Decimal('15000.00'),
            currency='INR',
            created_by=self.user,
        )

        edit_hist = RenewalHistory.capture_from_item(item, action='edit', actor=self.user)
        self.assertEqual(edit_hist.action, 'edit')
        self.assertEqual(edit_hist.issuing_authority, 'National Insurance')
        self.assertEqual(edit_hist.owner_email, 'riya@org1.com')
        self.assertEqual(edit_hist.previous_status, 'active')

        del_hist = RenewalHistory.capture_from_item(item, action='delete', actor=self.user)
        item_id = item.id
        item.delete()
        del_hist.refresh_from_db()
        self.assertIsNone(del_hist.original_item)
        self.assertEqual(del_hist.item_name, 'Office Fire Policy')
        self.assertEqual(del_hist.previous_cost, Decimal('15000.00'))

        log = AuditLog.record(
            organization=self.org1,
            user=self.user,
            action='delete',
            model_name='RenewalItem',
            record_id=item_id,
            old_values={'id': item_id, 'due_date': date(2026, 12, 31), 'cost': Decimal('15000.00')},
            new_values=None,
            description='Deleted test item',
        )
        self.assertEqual(log.old_values['cost'], '15000.00')
        self.assertEqual(log.old_values['due_date'], '2026-12-31')
        self.assertEqual(edit_hist.description, 'Annual fire cover')
        self.assertEqual(edit_hist.notes, '')

    def test_unrelated_update_fields_skips_relationship_queries(self):
        item = RenewalItem.objects.create(
            organization=self.org1,
            category=self.cat1,
            item_name='Status Only Item',
            due_date=date(2027, 1, 15),
            created_by=self.user,
        )
        fresh = RenewalItem.objects.only('id', 'status').get(pk=item.pk)
        fresh.status = 'cancelled'
        # Only SAVEPOINT + single UPDATE + RELEASE SAVEPOINT (no Category/previous_version/Contact queries)
        with CaptureQueriesContext(connection) as ctx:
            fresh.save(update_fields=['status'])
        sql_statements = [q['sql'] for q in ctx]
        self.assertFalse(any(sql.lstrip().upper().startswith('SELECT') for sql in sql_statements))
        self.assertEqual(
            sum(1 for sql in sql_statements if sql.lstrip().upper().startswith('UPDATE')),
            1,
        )

    def test_renewal_history_description_and_notes_default_to_empty_string(self):
        hist = RenewalHistory.objects.create(
            organization=self.org1,
            item_name='Manual Snapshot',
            category_name='Insurance',
            previous_due_date=date(2026, 12, 31),
        )
        self.assertEqual(hist.description, '')
        self.assertEqual(hist.notes, '')


class TrackerMigrationDefaultsTests(TransactionTestCase):

    def test_migration_0002_preserves_existing_renewal_history_with_empty_defaults(self):
        executor = MigrationExecutor(connection)
        target_0001 = [
            ('accounts', '0002_user_must_change_password'),
            ('organizations', '0002_organizationmembership_idx_orgmem_user_active_and_more'),
            ('tracker', '0001_initial'),
        ]
        executor.migrate(target_0001)

        try:
            apps_0001 = executor.loader.project_state(target_0001).apps
            UserModel = apps_0001.get_model('accounts', 'User')
            OrgModel = apps_0001.get_model('organizations', 'Organization')
            HistModel = apps_0001.get_model('tracker', 'RenewalHistory')

            u = UserModel.objects.create(username='histmiguser', password='x')
            org = OrgModel.objects.create(name='Hist Org', code='HORG', created_by=u)
            old_row = HistModel.objects.create(
                organization=org,
                item_name='Legacy Policy',
                category_name='Insurance',
                previous_due_date=date(2026, 11, 30),
            )

            target_0002 = [
                ('accounts', '0002_user_must_change_password'),
                ('organizations', '0002_organizationmembership_idx_orgmem_user_active_and_more'),
                ('tracker', '0002_alter_renewalhistory_options_renewalhistory_action_and_more'),
            ]
            executor = MigrationExecutor(connection)
            executor.migrate(target_0002)

            apps_0002 = executor.loader.project_state(target_0002).apps
            MigratedHist = apps_0002.get_model('tracker', 'RenewalHistory')
            migrated_row = MigratedHist.objects.get(pk=old_row.pk)
            self.assertEqual(migrated_row.item_name, 'Legacy Policy')
            self.assertEqual(migrated_row.action, 'renew')
            self.assertEqual(migrated_row.description, '')
            self.assertEqual(migrated_row.notes, '')
        finally:
            apps_curr = executor.loader.project_state([
                ('accounts', '0002_user_must_change_password'),
                ('organizations', '0002_organizationmembership_idx_orgmem_user_active_and_more'),
                ('tracker', '0002_alter_renewalhistory_options_renewalhistory_action_and_more'),
            ]).apps
            apps_curr.get_model('tracker', 'RenewalHistory').objects.all().delete()
            apps_curr.get_model('organizations', 'Organization').objects.all().delete()
            apps_curr.get_model('accounts', 'User').objects.all().delete()
            executor = MigrationExecutor(connection)
            executor.migrate([
                ('documents', '0002_alter_document_options_document_content_type_and_more'),
                ('notifications', '0003_alter_notificationcontact_scope_key'),
            ])

class CategoryViewTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='superadmin',
            password='Password123!',
            is_application_superuser=True,
        )

        self.admin = User.objects.create_user(
            username='companyadmin',
            password='Password123!',
        )

        self.regular = User.objects.create_user(
            username='regularuser',
            password='Password123!',
        )

        self.viewer = User.objects.create_user(
            username='vieweruser',
            password='Password123!',
        )

        self.org1 = Organization.objects.create(
            name='Company One',
            code='COMP1',
            created_by=self.superuser,
        )

        self.org2 = Organization.objects.create(
            name='Company Two',
            code='COMP2',
            created_by=self.superuser,
        )

        OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.admin,
            role='company_admin',
        )

        OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.regular,
            role='regular_user',
        )

        OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.viewer,
            role='viewer',
        )

        self.category = Category.objects.create(
            organization=self.org1,
            name='Insurance',
        )

    def test_company_admin_can_view_own_categories(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse('tracker:category_list', args=[self.org1.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Insurance')

    def test_company_admin_cannot_access_other_company(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse('tracker:category_list', args=[self.org2.id])
        )

        self.assertEqual(response.status_code, 404)

    def test_company_admin_can_create_category(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse('tracker:category_create', args=[self.org1.id]),
            {
                'name': 'Vehicle Registration',
                'description': 'Vehicle-related renewals',
                'default_alert_days': 30,
                'is_active': True,
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Category.objects.filter(
                organization=self.org1,
                name='Vehicle Registration',
            ).exists()
        )

    def test_regular_user_cannot_create_category(self):
        self.client.force_login(self.regular)

        response = self.client.get(
            reverse('tracker:category_create', args=[self.org1.id])
        )

        self.assertEqual(response.status_code, 403)

    def test_viewer_cannot_edit_category(self):
        self.client.force_login(self.viewer)

        response = self.client.get(
            reverse(
                'tracker:category_edit',
                args=[self.org1.id, self.category.id],
            )
        )

        self.assertEqual(response.status_code, 403)

    def test_superuser_can_access_any_company_categories(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse('tracker:category_list', args=[self.org2.id])
        )

        self.assertEqual(response.status_code, 200)