from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from organizations.permissions import get_permitted_categories
from tracker.models import RenewalItem


def get_report_date_range(period, *, days=7, start_date=None, end_date=None):
    today = timezone.localdate()

    if period == 'this_month':
        start = today
        end = (
            today.replace(day=28) + timedelta(days=4)
        ).replace(day=1) - timedelta(days=1)
    elif period == 'next_month':
        first_this_month = today.replace(day=1)
        start = (first_this_month + timedelta(days=32)).replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    elif period == 'this_year':
        start = today
        end = today.replace(month=12, day=31)
    elif period == 'custom':
        start = start_date or today
        end = end_date or (today + timedelta(days=days))
        if start > end:
            start, end = today, today + timedelta(days=days)

    else:  # next_7_days
        start = today
        end = today + timedelta(days=7)

    return start, end


def get_report_items(
        organization,
        *,
        start_date,
        end_date,
        category_id=None,
        search='',
        owner_id=None,
        sort_by='due_date',
        sort_order='asc',
        permitted_categories=None,
        user=None,
):
    items = RenewalItem.objects.filter(
        organization=organization,
        status='active',
        category__is_active=True,
        due_date__gte=start_date,
        due_date__lte=end_date,
    )

    if permitted_categories is not None:
        items = items.filter(category__in=permitted_categories)
    elif user is not None:
        items = items.filter(
            category__in=get_permitted_categories(
                user, organization, include_inactive=False
            )
        )

    if category_id:
        items = items.filter(category_id=category_id)

    if search:
        from django.db.models import Q
        items = items.filter(
            Q(item_name__icontains=search)
            | Q(reference_number__icontains=search)
        )

    if owner_id:
        items = items.filter(owner_id=owner_id, owner__is_active=True)

    if sort_by == 'renewal_cost':
        ordering = 'renewal_cost' if sort_order == 'asc' else '-renewal_cost'
        items = items.order_by('currency', ordering, 'due_date')
    else:
        ordering = 'due_date' if sort_order == 'asc' else '-due_date'
        items = items.order_by(ordering, 'item_name')

    return items.select_related('category', 'owner')


def get_finance_cost_summary(
        organization,
        *,
        start_date=None,
        end_date=None,
        category_id=None,
        search='',
        sort_by='due_date',
        sort_order='asc',
        permitted_categories=None,
        user=None,
):
    if start_date is None or end_date is None:
        start_date, end_date = get_report_date_range('next_month')

    items = get_report_items(
        organization,
        start_date=start_date,
        end_date=end_date,
        category_id=category_id,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        permitted_categories=permitted_categories,
        user=user,
    )

    category_totals = list(
        items.filter(renewal_cost__isnull=False)
        .values('category__name', 'currency')
        .annotate(total_cost=Sum('renewal_cost'))
        .order_by('currency', 'category__name')
    )

    grand_totals = defaultdict(lambda: Decimal('0.00'))

    for row in category_totals:
        grand_totals[row['currency']] += (
                row['total_cost'] or Decimal('0.00')
        )

    return {
        'items': items,
        'category_totals': category_totals,
        'grand_totals': dict(grand_totals),
        'start_date': start_date,
        'end_date': end_date,
    }


def get_upcoming_renewals(
        organization,
        days=30,
        category_id=None,
        permitted_categories=None,
        user=None,
):
    today = timezone.localdate()
    return get_report_items(
        organization,
        start_date=today,
        end_date=today + timedelta(days=days),
        category_id=category_id,
        permitted_categories=permitted_categories,
        user=user,
    )


def get_hr_expiry_report(
        organization,
        days=30,
        category_id=None,
        permitted_categories=None,
        user=None,
):
    today = timezone.localdate()
    end_date = today + timedelta(days=days)

    items = RenewalItem.objects.filter(
        organization=organization,
        status='active',
        category__is_active=True,
        due_date__gte=today,
        due_date__lte=end_date,
    )

    if permitted_categories is not None:
        items = items.filter(category__in=permitted_categories)
    elif user is not None:
        items = items.filter(
            category__in=get_permitted_categories(
                user, organization, include_inactive=False
            )
        )

    if category_id:
        items = items.filter(category_id=category_id)

    return items.select_related('category').order_by('due_date')
