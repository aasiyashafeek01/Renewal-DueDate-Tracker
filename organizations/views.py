
from django.contrib import messages
from django.shortcuts import redirect, render, get_object_or_404
from django.views.decorators.http import require_POST

from accounts.decorators import application_superuser_required
from .forms import OrganizationForm
from .models import Organization


@application_superuser_required
def organization_create(request):
    if request.method == 'POST':
        form = OrganizationForm(request.POST)

        if form.is_valid():
            organization = form.save(commit=False)
            organization.created_by = request.user
            organization.save()

            messages.success(
                request,
                f'Organization "{organization.name}" created successfully.'
            )

            return redirect('organizations:organization_create')
    else:
        form = OrganizationForm()

    return render(
        request,
        'organizations/organization_form.html',
        {
            'form': form,
            'role': 'Super User',
        }
    )


@application_superuser_required
def organization_update(request, pk):
    organization = get_object_or_404(Organization, pk=pk)

    if request.method == 'POST':
        form = OrganizationForm(request.POST, instance=organization)

        if form.is_valid():
            form.save()

            messages.success(
                request,
                f'Organization "{organization.name}" updated successfully.'
            )

            return redirect('organizations:organization_list')
    else:
        form = OrganizationForm(instance=organization)

    return render(
        request,
        'organizations/organization_form.html',
        {
            'form': form,
            'organization': organization,
            'role': 'Super User',
        }
    )


@application_superuser_required
def organization_list(request):
    organizations = Organization.objects.all().order_by('-created_at')

    return render(
        request,
        'organizations/organization_list.html',
        {
            'organizations': organizations,
            'role': 'Super User',
        }
    )


@application_superuser_required
@require_POST
def organization_toggle_status(request, pk):
    organization = get_object_or_404(Organization, pk=pk)

    organization.is_active = not organization.is_active
    organization.save(update_fields=['is_active'])

    if organization.is_active:
        messages.success(request, 'Organization activated successfully.')
    else:
        messages.success(request, 'Organization deactivated successfully.')

    return redirect('organizations:organization_list')
