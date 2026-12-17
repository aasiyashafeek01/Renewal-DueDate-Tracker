from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from organizations.models import Organization, OrganizationMembership
from tracker.models import RenewalItem
from reports.services import get_upcoming_renewals


@login_required
def dashboard_home(request):
    user = request.user

    if user.is_application_superuser:
        organizations = Organization.objects.filter(
            is_active=True
        ).order_by('name')

        companies = [
            {
                'organization': organization,
                'role': 'Super User',
            }
            for organization in organizations
        ]
    else:
        memberships = OrganizationMembership.objects.filter(
            user=user,
            is_active=True,
            organization__is_active=True,
        ).select_related('organization').order_by('organization__name')

        companies = [
            {
                'organization': membership.organization,
                'role': membership.get_role_display(),
            }
            for membership in memberships
        ]

    return render(request, 'dashboard/home.html', {
        'companies': companies,
    })


@login_required
def organization_dashboard(request, organization_id):
    user = request.user

    if user.is_application_superuser:
        organization = get_object_or_404(
            Organization,
            pk=organization_id,
            is_active=True,
        )
        role = 'Super User'
    else:
        membership = get_object_or_404(
            OrganizationMembership.objects.select_related('organization'),
            user=user,
            organization_id=organization_id,
            is_active=True,
            organization__is_active=True,
        )
        organization = membership.organization
        role = membership.get_role_display()

    today = timezone.localdate()

    active_items = RenewalItem.objects.filter(
        organization=organization,
        status='active',
    )

    upcoming_items = get_upcoming_renewals(
        organization,
        days=30,
    )

    overdue_items = active_items.filter(
        due_date__lt=today,
    ).select_related('category').order_by('due_date')

    recent_items = RenewalItem.objects.filter(
        organization=organization,
    ).select_related('category').order_by('-created_at')[:5]

    return render(request, 'dashboard/organization_dashboard.html', {
        'organization': organization,
        'role': role,
        'total_active': active_items.count(),
        'upcoming_items': upcoming_items[:5],
        'upcoming_count': upcoming_items.count(),
        'overdue_items': overdue_items[:5],
        'overdue_count': overdue_items.count(),
        'recent_items': recent_items,
    })