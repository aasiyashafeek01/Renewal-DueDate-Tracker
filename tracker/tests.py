from datetime import date
from decimal import Decimal
from io import BytesIO
from openpyxl import Workbook, load_workbook

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .import_services import validate_excel_file, import_renewal_items
from .models import AuditLog, Category, RenewalHistory, RenewalItem
from accounts.models import User
from organizations.models import Organization, OrganizationMembership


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


class RenewalItemViewTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='item_superuser',
            password='Password123!',
            is_application_superuser=True,
        )
        self.admin = User.objects.create_user(
            username='item_admin',
            password='Password123!',
        )
        self.regular = User.objects.create_user(
            username='item_regular',
            password='Password123!',
        )
        self.viewer = User.objects.create_user(
            username='item_viewer',
            password='Password123!',
        )

        self.org1 = Organization.objects.create(
            name='Item Company One',
            code='ITEM1',
            created_by=self.superuser,
        )
        self.org2 = Organization.objects.create(
            name='Item Company Two',
            code='ITEM2',
            created_by=self.superuser,
        )

        for user, role in [
            (self.admin, 'company_admin'),
            (self.regular, 'regular_user'),
            (self.viewer, 'viewer'),
        ]:
            OrganizationMembership.objects.create(
                organization=self.org1,
                user=user,
                role=role,
            )

        self.category = Category.objects.create(
            organization=self.org1,
            name='Insurance',
        )

        self.item = RenewalItem.objects.create(
            organization=self.org1,
            category=self.category,
            item_name='Office Insurance',
            due_date=date(2027, 5, 1),
            created_by=self.admin,
        )

    def test_admin_can_create_item(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse('tracker:item_create', args=[self.org1.id]),
            {
                'item_name': 'Vehicle Insurance',
                'category': self.category.id,
                'reference_number': 'INS-100',
                'issue_date': '2026-05-01',
                'due_date': '2027-05-01',
                'issuing_authority': 'Insurance Company',
                'description': 'Vehicle cover',
                'owner_name': 'Riya',
                'owner_email': 'riya@example.com',
                'renewal_cost': '15000.00',
                'currency': 'INR',
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            RenewalItem.objects.filter(
                organization=self.org1,
                item_name='Vehicle Insurance',
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action='create',
                model_name='RenewalItem',
            ).exists()
        )

    def test_regular_user_cannot_create_item(self):
        self.client.force_login(self.regular)

        response = self.client.get(
            reverse('tracker:item_create', args=[self.org1.id])
        )

        self.assertEqual(response.status_code, 403)

    def test_regular_user_can_edit_item(self):
        self.client.force_login(self.regular)

        response = self.client.post(
            reverse(
                'tracker:item_edit',
                args=[self.org1.id, self.item.pk],
            ),
            {
                'item_name': 'Updated Office Insurance',
                'category': self.category.id,
                'reference_number': '',
                'issue_date': '',
                'due_date': '2027-06-01',
                'issuing_authority': '',
                'description': 'Updated details',
                'owner_name': '',
                'owner_email': '',
                'renewal_cost': '',
                'currency': 'INR',
            },
        )

        self.assertEqual(response.status_code, 302)

        self.item.refresh_from_db()
        self.assertEqual(self.item.item_name, 'Updated Office Insurance')
        self.assertTrue(
            RenewalHistory.objects.filter(
                original_item=self.item,
                action='edit',
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action='update').exists()
        )

    def test_viewer_cannot_edit_item(self):
        self.client.force_login(self.viewer)

        response = self.client.get(
            reverse(
                'tracker:item_edit',
                args=[self.org1.id, self.item.pk],
            )
        )

        self.assertEqual(response.status_code, 403)

    def test_viewer_can_view_item(self):
        self.client.force_login(self.viewer)

        response = self.client.get(
            reverse(
                'tracker:item_detail',
                args=[self.org1.id, self.item.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Office Insurance')

    def test_admin_cannot_view_another_organizations_item(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse(
                'tracker:item_detail',
                args=[self.org2.id, self.item.pk],
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_admin_can_delete_item_and_history_is_preserved(self):
        self.client.force_login(self.admin)
        item_id = self.item.pk

        response = self.client.post(
            reverse(
                'tracker:item_delete',
                args=[self.org1.id, item_id],
            )
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(RenewalItem.objects.filter(pk=item_id).exists())

        history = RenewalHistory.objects.get(
            item_name='Office Insurance',
            action='delete',
        )
        self.assertIsNone(history.original_item)

        self.assertTrue(
            AuditLog.objects.filter(
                action='delete',
                record_id=str(item_id),
            ).exists()
        )

    def test_regular_user_cannot_delete_item(self):
        self.client.force_login(self.regular)

        response = self.client.post(
            reverse(
                'tracker:item_delete',
                args=[self.org1.id, self.item.pk],
            )
        )

        self.assertEqual(response.status_code, 403)
        self.assertTrue(RenewalItem.objects.filter(pk=self.item.pk).exists())

    def test_search_filters_items(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse('tracker:item_list', args=[self.org1.id]),
            {'q': 'Office Insurance'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Office Insurance')

    def test_regular_user_can_renew_active_item(self):
        self.client.force_login(self.regular)

        response = self.client.post(
            reverse(
                'tracker:item_renew',
                args=[self.org1.id, self.item.pk],
            ),
            {
                'item_name': 'Office Insurance',
                'category': self.category.id,
                'reference_number': '',
                'issue_date': date.today().isoformat(),
                'due_date': '2028-05-01',
                'issuing_authority': '',
                'description': '',
                'owner_name': '',
                'owner_email': '',
                'renewal_cost': '',
                'currency': 'INR',
            },
        )

        self.assertEqual(response.status_code, 302)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'renewed')

        new_item = RenewalItem.objects.get(previous_version=self.item)
        self.assertEqual(new_item.status, 'active')
        self.assertEqual(new_item.due_date, date(2028, 5, 1))

        self.assertTrue(
            RenewalHistory.objects.filter(
                original_item=self.item,
                renewed_to=new_item,
                action='renew',
            ).exists()
        )

        self.assertTrue(
            AuditLog.objects.filter(
                action='renew',
                record_id=str(self.item.pk),
            ).exists()
        )

        self.assertTrue(
            AuditLog.objects.filter(
                action='create',
                record_id=str(new_item.pk),
            ).exists()
        )

    def test_regular_user_can_renew_expired_item(self):
        self.item.status = 'expired'
        self.item.save(update_fields=['status'])

        self.client.force_login(self.regular)

        response = self.client.post(
            reverse(
                'tracker:item_renew',
                args=[self.org1.id, self.item.pk],
            ),
            {
                'item_name': 'Office Insurance',
                'category': self.category.id,
                'reference_number': '',
                'issue_date': date.today().isoformat(),
                'due_date': '2028-05-01',
                'issuing_authority': '',
                'description': '',
                'owner_name': '',
                'owner_email': '',
                'renewal_cost': '',
                'currency': 'INR',
            },
        )

        self.assertEqual(response.status_code, 302)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'renewed')
        self.assertTrue(
            RenewalItem.objects.filter(
                previous_version=self.item,
            ).exists()
        )

    def test_regular_user_can_cancel_active_item(self):
        self.client.force_login(self.regular)

        response = self.client.post(
            reverse(
                'tracker:item_cancel',
                args=[self.org1.id, self.item.pk],
            )
        )

        self.assertEqual(response.status_code, 302)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'cancelled')
        self.assertTrue(
            RenewalItem.objects.filter(pk=self.item.pk).exists()
        )

        self.assertTrue(
            RenewalHistory.objects.filter(
                original_item=self.item,
                action='cancel',
            ).exists()
        )

        self.assertTrue(
            AuditLog.objects.filter(
                action='cancel',
                record_id=str(self.item.pk),
            ).exists()
        )

    def test_viewer_cannot_renew_item(self):
        self.client.force_login(self.viewer)

        response = self.client.get(
            reverse(
                'tracker:item_renew',
                args=[self.org1.id, self.item.pk],
            )
        )

        self.assertEqual(response.status_code, 403)

    def test_viewer_cannot_cancel_item(self):
        self.client.force_login(self.viewer)

        response = self.client.post(
            reverse(
                'tracker:item_cancel',
                args=[self.org1.id, self.item.pk],
            )
        )

        self.assertEqual(response.status_code, 403)

    def test_cancelled_item_cannot_be_renewed(self):
        self.item.status = 'cancelled'
        self.item.save(update_fields=['status'])

        self.client.force_login(self.regular)

        response = self.client.get(
            reverse(
                'tracker:item_renew',
                args=[self.org1.id, self.item.pk],
            )
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            RenewalItem.objects.filter(
                previous_version=self.item,
            ).exists()
        )
        self.assertFalse(
            RenewalHistory.objects.filter(
                original_item=self.item,
                action='renew',
            ).exists()
        )

    def test_renewed_item_cannot_be_cancelled(self):
        self.item.status = 'renewed'
        self.item.save(update_fields=['status'])

        self.client.force_login(self.regular)

        response = self.client.post(
            reverse(
                'tracker:item_cancel',
                args=[self.org1.id, self.item.pk],
            )
        )

        self.assertEqual(response.status_code, 302)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'renewed')
        self.assertFalse(
            RenewalHistory.objects.filter(
                original_item=self.item,
                action='cancel',
            ).exists()
        )

class ExcelImportTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user(
            username='excel_admin',
            password='Password123!',
        )

        self.other_admin = User.objects.create_user(
            username='excel_other_admin',
            password='Password123!',
        )

        self.viewer = User.objects.create_user(
            username='excel_viewer',
            password='Password123!',
        )

        self.organization = Organization.objects.create(
            name='Excel Test Company',
            code='EXCEL1',
            created_by=self.admin,
        )

        OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.admin,
            role='company_admin',
        )

        OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.other_admin,
            role='company_admin',
        )

        OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.viewer,
            role='viewer',
        )

        self.category = Category.objects.create(
            organization=self.organization,
            name='Insurance',
        )

    def create_excel_file(self, rows, filename='items.xlsx'):
        workbook = Workbook()
        worksheet = workbook.active

        for row in rows:
            worksheet.append(row)

        output = BytesIO()
        workbook.save(output)
        output.seek(0)

        return SimpleUploadedFile(
            filename,
            output.read(),
            content_type=(
                'application/vnd.openxmlformats-officedocument.'
                'spreadsheetml.sheet'
            ),
        )

    def test_valid_excel_file_passes_validation(self):
        excel_file = self.create_excel_file([
            ['item_name', 'category', 'due_date'],
            ['Office Insurance', 'Insurance', '2027-06-30'],
        ])

        valid_rows, errors = validate_excel_file(
            excel_file,
            self.organization,
        )

        self.assertEqual(len(valid_rows), 1)
        self.assertEqual(errors, [])
        self.assertEqual(
            valid_rows[0]['item_name'],
            'Office Insurance',
        )
        self.assertEqual(
            valid_rows[0]['category_id'],
            self.category.id,
        )

    def test_invalid_category_is_rejected(self):
        excel_file = self.create_excel_file([
            ['item_name', 'category', 'due_date'],
            ['Office Insurance', 'Unknown Category', '2027-06-30'],
        ])

        valid_rows, errors = validate_excel_file(
            excel_file,
            self.organization,
        )

        self.assertEqual(valid_rows, [])
        self.assertEqual(len(errors), 1)
        self.assertIn(
            'does not exist',
            errors[0]['messages'][0],
        )

    def test_missing_required_column_is_rejected(self):
        excel_file = self.create_excel_file([
            ['item_name', 'category'],
            ['Office Insurance', 'Insurance'],
        ])

        valid_rows, errors = validate_excel_file(
            excel_file,
            self.organization,
        )

        self.assertEqual(valid_rows, [])
        self.assertTrue(errors)
        self.assertIn('due_date', errors[0])

    def test_import_creates_items_and_audit_logs(self):
        excel_file = self.create_excel_file([
            ['item_name', 'category', 'due_date'],
            ['Office Insurance', 'Insurance', '2027-06-30'],
        ])

        valid_rows, errors = validate_excel_file(
            excel_file,
            self.organization,
        )

        self.assertFalse(errors)

        imported_count = import_renewal_items(
            valid_rows,
            self.organization,
            self.admin,
        )

        self.assertEqual(imported_count, 1)

        item = RenewalItem.objects.get(
            organization=self.organization,
            item_name='Office Insurance',
        )

        self.assertEqual(item.category, self.category)
        self.assertEqual(item.created_by, self.admin)

        self.assertTrue(
            AuditLog.objects.filter(
                organization=self.organization,
                action='create',
                record_id=str(item.pk),
            ).exists()
        )

    def test_company_admin_can_preview_and_confirm_import(self):
        self.client.force_login(self.admin)

        excel_file = self.create_excel_file([
            ['item_name', 'category', 'due_date'],
            ['Office Insurance', 'Insurance', '2027-06-30'],
        ])

        response = self.client.post(
            reverse(
                'tracker:item_import',
                args=[self.organization.id],
            ),
            {
                'action': 'preview',
                'excel_file': excel_file,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['can_confirm'])
        self.assertContains(response, 'Insurance')

        response = self.client.post(
            reverse(
                'tracker:item_import',
                args=[self.organization.id],
            ),
            {'action': 'confirm'},
        )

        self.assertEqual(response.status_code, 302)

        self.assertTrue(
            RenewalItem.objects.filter(
                organization=self.organization,
                item_name='Office Insurance',
            ).exists()
        )

    def test_invalid_file_extension_shows_form_error(self):
        self.client.force_login(self.admin)

        invalid_file = SimpleUploadedFile(
            'items.csv',
            b'invalid file',
            content_type='text/csv',
        )

        response = self.client.post(
            reverse(
                'tracker:item_import',
                args=[self.organization.id],
            ),
            {
                'action': 'preview',
                'excel_file': invalid_file,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].errors)
        self.assertContains(response, 'Only .xlsx Excel files are supported.')

    def test_viewer_cannot_access_excel_import(self):
        self.client.force_login(self.viewer)

        response = self.client.get(
            reverse(
                'tracker:item_import',
                args=[self.organization.id],
            )
        )

        self.assertEqual(response.status_code, 403)

    def test_another_user_cannot_confirm_someone_elses_preview(self):
        self.client.force_login(self.admin)

        excel_file = self.create_excel_file([
            ['item_name', 'category', 'due_date'],
            ['Office Insurance', 'Insurance', '2027-06-30'],
        ])

        self.client.post(
            reverse(
                'tracker:item_import',
                args=[self.organization.id],
            ),
            {
                'action': 'preview',
                'excel_file': excel_file,
            },
        )

        # Switch to another authorized company admin.
        self.client.force_login(self.other_admin)

        response = self.client.post(
            reverse(
                'tracker:item_import',
                args=[self.organization.id],
            ),
            {'action': 'confirm'},
        )

        self.assertEqual(response.status_code, 302)

        self.assertFalse(
            RenewalItem.objects.filter(
                organization=self.organization,
                item_name='Office Insurance',
            ).exists()
        )

    def test_blank_header_cells_are_ignored(self):
        excel_file = self.create_excel_file([
            ['item_name', 'category', 'due_date', None, None],
            ['Office Insurance', 'Insurance', '2027-06-30', None, None],
        ])

        valid_rows, errors = validate_excel_file(
            excel_file,
            self.organization,
        )

        self.assertEqual(len(valid_rows), 1)
        self.assertEqual(errors, [])

    def test_invalid_currency_is_rejected(self):
        excel_file = self.create_excel_file([
            ['item_name', 'category', 'due_date', 'currency'],
            ['Office Insurance', 'Insurance', '2027-06-30', 'IN1'],
        ])

        valid_rows, errors = validate_excel_file(
            excel_file,
            self.organization,
        )

        self.assertEqual(valid_rows, [])
        self.assertTrue(errors)
        self.assertIn(
            'Currency must contain exactly 3 alphabetic characters.',
            errors[0]['messages'],
        )

    def test_more_than_1000_rows_is_rejected(self):
        rows = [
            ['item_name', 'category', 'due_date'],
        ]

        for number in range(1001):
            rows.append([
                f'Insurance Item {number}',
                'Insurance',
                '2027-06-30',
            ])

        excel_file = self.create_excel_file(rows)

        valid_rows, errors = validate_excel_file(
            excel_file,
            self.organization,
        )

        self.assertEqual(valid_rows, [])
        self.assertIn('1000', errors[0])


class AuditLogExportTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='audit_superuser',
            password='Password123!',
            is_application_superuser=True,
        )

        self.admin = User.objects.create_user(
            username='audit_admin',
            password='Password123!',
        )

        self.regular = User.objects.create_user(
            username='audit_regular',
            password='Password123!',
        )

        self.viewer = User.objects.create_user(
            username='audit_viewer',
            password='Password123!',
        )

        self.org1 = Organization.objects.create(
            name='Audit Company One',
            code='AUDIT1',
            created_by=self.superuser,
        )

        self.org2 = Organization.objects.create(
            name='Audit Company Two',
            code='AUDIT2',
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

        self.log1 = AuditLog.record(
            organization=self.org1,
            user=self.admin,
            action='create',
            model_name='RenewalItem',
            record_id='ITEM-001',
            new_values={'name': 'Insurance Policy'},
            description='Created insurance policy',
        )

        self.log2 = AuditLog.record(
            organization=self.org2,
            user=self.superuser,
            action='update',
            model_name='Category',
            record_id='CAT-002',
            description='Updated another company category',
        )

    def test_superuser_can_export_all_logs_as_csv(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse('tracker:audit_log_export_csv')
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn('text/csv', response['Content-Type'])
        self.assertIn(b'Audit Company One', response.content)
        self.assertIn(b'Audit Company Two', response.content)

    def test_company_admin_can_export_own_logs_as_csv(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse(
                'tracker:audit_log_export_csv_org',
                args=[self.org1.id],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Audit Company One', response.content)
        self.assertNotIn(b'Audit Company Two', response.content)

    def test_company_admin_cannot_export_another_company(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse(
                'tracker:audit_log_export_csv_org',
                args=[self.org2.id],
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_regular_user_cannot_export_audit_logs(self):
        self.client.force_login(self.regular)

        response = self.client.get(
            reverse(
                'tracker:audit_log_export_csv_org',
                args=[self.org1.id],
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_viewer_cannot_export_audit_logs(self):
        self.client.force_login(self.viewer)

        response = self.client.get(
            reverse(
                'tracker:audit_log_export_excel_org',
                args=[self.org1.id],
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_superuser_can_export_excel(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse('tracker:audit_log_export_excel')
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            'spreadsheetml',
            response['Content-Type'],
        )

        workbook = load_workbook(
            BytesIO(response.content)
        )

        worksheet = workbook.active

        self.assertEqual(worksheet['A1'].value, 'Date & Time')
        self.assertEqual(worksheet['B1'].value, 'Organization')
        self.assertEqual(worksheet.max_row, 3)

    def test_export_respects_action_filter(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse('tracker:audit_log_export_csv'),
            {'action': 'create'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Created insurance policy', response.content)
        self.assertNotIn(
            b'Updated another company category',
            response.content,
        )
