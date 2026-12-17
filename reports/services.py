from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from tracker.models import RenewalItem

def get_upcoming_renewals(organization, days=30, category_id=None):
    today = timezone.localdate()
    end_date = today + timedelta(days=days)

    items = RenewalItem.objects.filter(
        organization=organization,
        status='active',
        category__is_active=True,
        due_date__gte=today,
        due_date__lte=end_date,
    )

    if category_id:
        items = items.filter(
            category_id=category_id,
            category__organization=organization,
        )

    return items.select_related('category').order_by('due_date')
def get_finance_cost_summary(organization):
    today = timezone.localdate()
    first_day_this_month = today.replace(day=1)

    first_day_next_month = (
        first_day_this_month + timedelta(days=32)
    ).replace(day=1)

    first_day_month_after_next = (
        first_day_next_month + timedelta(days=32)
    ).replace(day=1)

    items = RenewalItem.objects.filter(
        organization=organization,
        status='active',
        due_date__gte=first_day_next_month,
        due_date__lt=first_day_month_after_next,
    ).select_related('category').order_by('due_date')

    category_rows = RenewalItem.objects.filter(
        organization=organization,
        status='active',
        due_date__gte=first_day_next_month,
        due_date__lt=first_day_month_after_next,
        renewal_cost__isnull=False,
    ).values(
        'category__name',
        'currency',
    ).annotate(
        total_cost=Sum('renewal_cost'),
    ).order_by('currency', 'category__name')

    category_totals = list(category_rows)
    grand_totals = defaultdict(lambda: Decimal('0'))

    for row in category_totals:
        grand_totals[row['currency']] += row['total_cost']

    return {
        'items': items,
        'category_totals': category_totals,
        'grand_totals': dict(grand_totals),
        'start_date': first_day_next_month,
        'end_date': first_day_month_after_next - timedelta(days=1),
    }

def get_hr_expiry_report(organization, days=30, category_id=None):
    today = timezone.localdate()
    end_date = today + timedelta(days=days)

    items = RenewalItem.objects.filter(
        organization=organization,
        status='active',
        category__is_active=True,
        due_date__gte=today,
        due_date__lte=end_date,
    )

    if category_id:
        items = items.filter(category_id=category_id)

    return items.select_related('category').order_by('due_date')