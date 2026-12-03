from collections import defaultdict
from datetime import timedelta

from django.db.models import Count, Q, Sum
from django.utils import timezone

from tracker.models import Category, RenewalItem

def get_upcoming_renewals(organization, days=30):
    today = timezone.localdate()
    end_date = today + timedelta(days=days)

    return RenewalItem.objects.filter(
        organization=organization,
        status='active',
        due_date__gte=today,
        due_date__lte=end_date
    ).select_related('category').order_by('due_date')


def get_expired_items(organization):
    today = timezone.localdate()

    return RenewalItem.objects.filter(
        organization=organization,
        status='active',
        due_date__lt=today
    ).select_related('category').order_by('due_date')


def get_category_summary(organization):
    return Category.objects.filter(
        organization=organization,
        is_active=True
    ).annotate(
        item_count=Count(
            'renewal_items',
            filter=Q(renewal_items__status='active')
        )
    ).order_by('name')


def get_finance_cost_summary(organization):
    rows = RenewalItem.objects.filter(
        organization=organization,
        status='active',
        renewal_cost__isnull=False
    ).values(
        'category__name',
        'currency'
    ).annotate(
        total_cost=Sum('renewal_cost')
    ).order_by('currency', 'category__name')

    grand_totals = defaultdict(lambda: 0)

    for row in rows:
        grand_totals[row['currency']] += row['total_cost']

    return {
        'rows': rows,
        'grand_totals': dict(grand_totals)
    }


def get_hr_expiry_report(organization, days=90):
    today = timezone.localdate()
    end_date = today + timedelta(days=days)

    return RenewalItem.objects.filter(
        organization=organization,
        status='active',
        due_date__gte=today,
        due_date__lte=end_date
    ).values(
        'item_name',
        'category__name',
        'reference_number',
        'due_date',
        'owner_name',
        'owner_email',
        'status'
    ).order_by('due_date')