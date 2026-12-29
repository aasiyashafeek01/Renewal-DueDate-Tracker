
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from organizations.models import (
    MembershipCategoryPermission,
    Organization,
    OrganizationMembership,
)
from tracker.models import Category, RenewalItem

from .services import (
    get_upcoming_renewals,
    get_finance_cost_summary,
    get_hr_expiry_report,
)

User = get_user_model()


class ReportsTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username='reportuser',
            email='report@example.com',
            password='TestPassword123!',
        )

        self.organization = Organization.objects.create(
            name='Test Company',
            code='REPORT001',
        )

        OrganizationMembership.objects.create(
            organization=self.organization,
            user=self.user,
            role='company_admin',
        )

        self.category = Category.objects.create(
            organization=self.organization,
            name='Software',
        )

        self.second_category = Category.objects.create(
            organization=self.organization,
            name='Insurance',
        )

        self.client.force_login(self.user)

    def create_item(
        self,
        name,
        category=None,
        due_date=None,
        cost=None,
        currency='INR',
        organization=None,
        status='active',
    ):
        return RenewalItem.objects.create(
            organization=organization or self.organization,
            category=category or self.category,
            item_name=name,
            due_date=due_date or date(2026, 12, 20),
            renewal_cost=cost,
            currency=currency,
            status=status,
        )

    # Renewal Due Report tests

    @patch('reports.services.timezone.localdate')
    def test_upcoming_report_filters_by_date(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        included = self.create_item(
            'December Renewal',
            due_date=date(2026, 12, 20),
        )

        self.create_item(
            'Future Renewal',
            due_date=date(2027, 2, 1),
        )

        self.create_item(
            'Past Renewal',
            due_date=date(2026, 12, 10),
        )

        items = get_upcoming_renewals(self.organization, days=30)

        self.assertEqual(list(items), [included])

    @patch('reports.services.timezone.localdate')
    def test_upcoming_report_filters_by_category(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        software_item = self.create_item(
            'Software Renewal',
            category=self.category,
        )

        self.create_item(
            'Insurance Renewal',
            category=self.second_category,
        )

        items = get_upcoming_renewals(
            self.organization,
            days=30,
            category_id=self.category.id,
        )

        self.assertEqual(list(items), [software_item])

    @patch('reports.services.timezone.localdate')
    def test_upcoming_report_view_loads(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        self.create_item('Upcoming Software')

        response = self.client.get(
            reverse(
                'reports:upcoming',
                args=[self.organization.id],
            ),
            {
                'period': 'custom',
                'days': 30,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Upcoming Software')

    # Finance Report service tests

    @patch('reports.services.timezone.localdate')
    def test_finance_report_uses_next_calendar_month(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        january_first = self.create_item(
            'January First',
            due_date=date(2027, 1, 1),
            cost=Decimal('100.00'),
        )

        january_last = self.create_item(
            'January Last',
            due_date=date(2027, 1, 31),
            cost=Decimal('200.00'),
        )

        self.create_item(
            'December Item',
            due_date=date(2026, 12, 31),
            cost=Decimal('50.00'),
        )

        self.create_item(
            'February Item',
            due_date=date(2027, 2, 1),
            cost=Decimal('75.00'),
        )

        summary = get_finance_cost_summary(self.organization)

        self.assertEqual(
            list(summary['items']),
            [january_first, january_last],
        )

        self.assertEqual(summary['start_date'], date(2027, 1, 1))
        self.assertEqual(summary['end_date'], date(2027, 1, 31))

    @patch('reports.services.timezone.localdate')
    def test_finance_report_handles_year_boundary(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        summary = get_finance_cost_summary(self.organization)

        self.assertEqual(summary['start_date'], date(2027, 1, 1))
        self.assertEqual(summary['end_date'], date(2027, 1, 31))

    @patch('reports.services.timezone.localdate')
    def test_finance_report_calculates_category_totals(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        self.create_item(
            'Software One',
            category=self.category,
            due_date=date(2027, 1, 10),
            cost=Decimal('100.00'),
            currency='INR',
        )

        self.create_item(
            'Software Two',
            category=self.category,
            due_date=date(2027, 1, 15),
            cost=Decimal('50.00'),
            currency='INR',
        )

        self.create_item(
            'Insurance One',
            category=self.second_category,
            due_date=date(2027, 1, 20),
            cost=Decimal('200.00'),
            currency='INR',
        )

        summary = get_finance_cost_summary(self.organization)

        totals = {
            (row['category__name'], row['currency']): row['total_cost']
            for row in summary['category_totals']
        }

        self.assertEqual(
            totals[('Software', 'INR')],
            Decimal('150.00'),
        )

        self.assertEqual(
            totals[('Insurance', 'INR')],
            Decimal('200.00'),
        )

    @patch('reports.services.timezone.localdate')
    def test_finance_report_keeps_currencies_separate(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        self.create_item(
            'INR Renewal',
            due_date=date(2027, 1, 10),
            cost=Decimal('100.00'),
            currency='INR',
        )

        self.create_item(
            'USD Renewal',
            due_date=date(2027, 1, 15),
            cost=Decimal('50.00'),
            currency='USD',
        )

        summary = get_finance_cost_summary(self.organization)

        self.assertEqual(
            summary['grand_totals'],
            {
                'INR': Decimal('100.00'),
                'USD': Decimal('50.00'),
            },
        )

    @patch('reports.services.timezone.localdate')
    def test_finance_report_includes_items_without_cost(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        item = self.create_item(
            'Cost Not Recorded',
            due_date=date(2027, 1, 10),
            cost=None,
        )

        summary = get_finance_cost_summary(self.organization)

        self.assertIn(item, summary['items'])
        self.assertEqual(summary['category_totals'], [])
        self.assertEqual(summary['grand_totals'], {})

    @patch('reports.services.timezone.localdate')
    def test_finance_report_view_loads(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        self.create_item(
            'Finance View Item',
            due_date=date(2027, 1, 10),
            cost=Decimal('500.00'),
        )

        response = self.client.get(
            reverse(
                'reports:financial',
                args=[self.organization.id],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Finance View Item')
        self.assertContains(response, '500.00')

    # CSV export tests

    @patch('reports.services.timezone.localdate')
    def test_upcoming_csv_export(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        self.create_item('CSV Upcoming Item')

        response = self.client.get(
            reverse(
                'reports:export_upcoming',
                args=[self.organization.id],
            ),
            {
                'period': 'custom',
                'days': 30,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response['Content-Type'],
            'text/csv; charset=utf-8',
        )
        self.assertIn(
            'CSV Upcoming Item',
            response.content.decode('utf-8-sig'),
        )

    @patch('reports.services.timezone.localdate')
    def test_finance_csv_export(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        self.create_item(
            'CSV Finance Item',
            due_date=date(2027, 1, 10),
            cost=Decimal('300.00'),
        )

        response = self.client.get(
            reverse(
                'reports:export_financial',
                args=[self.organization.id],
            )
        )

        content = response.content.decode('utf-8-sig')

        self.assertEqual(response.status_code, 200)
        self.assertIn('CSV Finance Item', content)
        self.assertIn('Category Total', content)
        self.assertIn('Grand Total', content)

    # Access control tests

    def test_reports_require_login(self):
        self.client.logout()

        response = self.client.get(
            reverse(
                'reports:home',
                args=[self.organization.id],
            )
        )

        self.assertEqual(response.status_code, 302)

    def test_user_without_organization_access_is_denied(self):
        other_user = User.objects.create_user(
            username='outsider',
            email='outsider@example.com',
            password='TestPassword123!',
        )

        self.client.force_login(other_user)

        response = self.client.get(
            reverse(
                'reports:home',
                args=[self.organization.id],
            )
        )

        self.assertEqual(response.status_code, 404)

    # HR Document Expiry Report tests

    @patch('reports.services.timezone.localdate')
    def test_hr_expiry_report_view_loads(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        self.create_item('Passport Document')

        response = self.client.get(
            reverse(
                'reports:hr_expiry',
                args=[self.organization.id],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Passport Document')
        self.assertNotContains(response, 'Renewal Cost')

    @patch('reports.services.timezone.localdate')
    def test_hr_expiry_csv_export(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        self.create_item(
            'Employee Visa',
            due_date=date(2026, 12, 20),
            cost=Decimal('500.00'),
        )

        response = self.client.get(
            reverse(
                'reports:export_hr_expiry',
                args=[self.organization.id],
            )
        )

        content = response.content.decode('utf-8-sig')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response['Content-Type'],
            'text/csv; charset=utf-8',
        )
        self.assertIn('Employee Visa', content)
        self.assertIn('Issuing Authority', content)
        self.assertNotIn('Renewal Cost', content)
        self.assertNotIn('500.00', content)


class ReportCategoryPermissionTests(TestCase):

    def setUp(self):
        self.superuser = User.objects.create_user(
            username='rep_super',
            password='Password123!',
            is_application_superuser=True,
        )
        self.admin = User.objects.create_user(
            username='rep_admin',
            password='Password123!',
        )
        self.regular_one = User.objects.create_user(
            username='rep_reg_one',
            password='Password123!',
        )
        self.viewer_one = User.objects.create_user(
            username='rep_view_one',
            password='Password123!',
        )
        self.regular_all = User.objects.create_user(
            username='rep_reg_all',
            password='Password123!',
        )

        self.organization = Organization.objects.create(
            name='Report Perm Co',
            code='REPPERM',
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

        self.cat_allowed = Category.objects.create(organization=self.organization, name='Allowed Software')
        self.cat_hidden = Category.objects.create(organization=self.organization, name='Hidden Insurance')

        MembershipCategoryPermission.objects.create(membership=reg_mem, category=self.cat_allowed, granted_by=self.admin)
        MembershipCategoryPermission.objects.create(membership=view_mem, category=self.cat_allowed, granted_by=self.admin)

        self.allowed_item = RenewalItem.objects.create(
            organization=self.organization,
            category=self.cat_allowed,
            item_name='Allowed CRM',
            due_date=date(2027, 1, 15),
            renewal_cost=Decimal('100.00'),
            currency='INR',
            created_by=self.admin,
        )
        self.hidden_item = RenewalItem.objects.create(
            organization=self.organization,
            category=self.cat_hidden,
            item_name='Hidden Policy',
            due_date=date(2027, 1, 20),
            renewal_cost=Decimal('900.00'),
            currency='INR',
            created_by=self.admin,
        )

    @patch('reports.services.timezone.localdate')
    def test_restricted_users_cannot_view_or_export_unassigned_category_in_reports(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        for restricted_user in (self.regular_one, self.viewer_one):
            self.client.force_login(restricted_user)

            # Upcoming report + export
            up_resp = self.client.get(
                reverse('reports:upcoming', args=[self.organization.id]),
                {'period': 'custom', 'days': 60},
            )
            self.assertEqual(up_resp.status_code, 200)
            self.assertContains(up_resp, 'Allowed CRM')
            self.assertNotContains(up_resp, 'Hidden Policy')
            self.assertQuerySetEqual(up_resp.context['categories'], [self.cat_allowed], transform=lambda c: c)

            self.assertEqual(
                self.client.get(
                    reverse('reports:upcoming', args=[self.organization.id]),
                    {'period': 'custom', 'days': 60, 'category_id': self.cat_hidden.id},
                ).status_code,
                403,
            )

            up_csv = self.client.get(
                reverse('reports:export_upcoming', args=[self.organization.id]),
                {'period': 'custom', 'days': 60},
            ).content.decode('utf-8-sig')
            self.assertIn('Allowed CRM', up_csv)
            self.assertNotIn('Hidden Policy', up_csv)
            self.assertEqual(
                self.client.get(
                    reverse('reports:export_upcoming', args=[self.organization.id]),
                    {'period': 'custom', 'days': 60, 'category_id': self.cat_hidden.id},
                ).status_code,
                403,
            )

            # Financial report + export (totals must exclude hidden category)
            fin_resp = self.client.get(reverse('reports:financial', args=[self.organization.id]))
            self.assertEqual(fin_resp.status_code, 200)
            self.assertContains(fin_resp, 'Allowed CRM')
            self.assertNotContains(fin_resp, 'Hidden Policy')
            self.assertEqual(fin_resp.context['grand_totals'], {'INR': Decimal('100.00')})

            self.assertEqual(
                self.client.get(
                    reverse('reports:financial', args=[self.organization.id]),
                    {'category_id': self.cat_hidden.id},
                ).status_code,
                403,
            )

            fin_csv = self.client.get(
                reverse('reports:export_financial', args=[self.organization.id])
            ).content.decode('utf-8-sig')
            self.assertIn('Allowed CRM', fin_csv)
            self.assertNotIn('Hidden Policy', fin_csv)
            self.assertNotIn('900.00', fin_csv)
            self.assertEqual(
                self.client.get(
                    reverse('reports:export_financial', args=[self.organization.id]),
                    {'category_id': self.cat_hidden.id},
                ).status_code,
                403,
            )

            # HR Expiry report + export
            hr_resp = self.client.get(
                reverse('reports:hr_expiry', args=[self.organization.id]),
                {'days': 60},
            )
            self.assertEqual(hr_resp.status_code, 200)
            self.assertContains(hr_resp, 'Allowed CRM')
            self.assertNotContains(hr_resp, 'Hidden Policy')
            self.assertEqual(
                self.client.get(
                    reverse('reports:hr_expiry', args=[self.organization.id]),
                    {'days': 60, 'category_id': self.cat_hidden.id},
                ).status_code,
                403,
            )
            hr_csv = self.client.get(
                reverse('reports:export_hr_expiry', args=[self.organization.id]),
                {'days': 60},
            ).content.decode('utf-8-sig')
            self.assertIn('Allowed CRM', hr_csv)
            self.assertNotIn('Hidden Policy', hr_csv)

    @patch('reports.services.timezone.localdate')
    def test_report_services_enforce_user_categories_and_privileged_roles_see_all(self, mock_today):
        mock_today.return_value = date(2026, 12, 11)

        self.assertEqual(
            list(get_upcoming_renewals(self.organization, days=60, user=self.regular_one)),
            [self.allowed_item],
        )
        self.assertEqual(
            list(get_hr_expiry_report(self.organization, days=60, user=self.viewer_one)),
            [self.allowed_item],
        )
        fin_summary = get_finance_cost_summary(self.organization, user=self.regular_one)
        self.assertEqual(fin_summary['grand_totals'], {'INR': Decimal('100.00')})

        for full_user in (self.regular_all, self.admin, self.superuser):
            self.client.force_login(full_user)
            fin_resp = self.client.get(reverse('reports:financial', args=[self.organization.id]))
            self.assertEqual(fin_resp.status_code, 200)
            self.assertEqual(fin_resp.context['grand_totals'], {'INR': Decimal('1000.00')})