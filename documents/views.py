
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from documents.models import Document
from organizations.permissions import (
    can_access_category,
    can_edit_items,
    get_accessible_organizations,
)
from tracker.models import AuditLog, RenewalItem


@login_required
def document_upload(request, organization_id, item_pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_edit_items(request.user, organization):
        raise PermissionDenied

    item = get_object_or_404(
        RenewalItem.objects.select_related('category'),
        pk=item_pk,
        organization=organization,
    )

    if not can_access_category(request.user, organization, item.category):
        raise PermissionDenied

    if request.method != 'POST':
        return redirect(
            'tracker:item_detail',
            organization_id=organization.id,
            pk=item.pk,
        )

    uploaded_files = request.FILES.getlist('files')

    if not uploaded_files:
        messages.error(request, 'Please select at least one file.')
        return redirect(
            'tracker:item_detail',
            organization_id=organization.id,
            pk=item.pk,
        )

    # Validate every file before saving any of them.
    pending_documents = []

    for uploaded_file in uploaded_files:
        if uploaded_file.size == 0:
            messages.error(
                request,
                f'{uploaded_file.name}: Empty files cannot be uploaded.',
            )
            return redirect(
                'tracker:item_detail',
                organization_id=organization.id,
                pk=item.pk,
            )

        document = Document(
            renewal_item=item,
            file=uploaded_file,
            original_filename=os.path.basename(uploaded_file.name),
            content_type=uploaded_file.content_type or '',
            uploaded_by=request.user,
        )

        try:
            document.full_clean()
        except ValidationError as exc:
            messages.error(
                request,
                f'{uploaded_file.name}: {"; ".join(exc.messages)}',
            )
            return redirect(
                'tracker:item_detail',
                organization_id=organization.id,
                pk=item.pk,
            )

        pending_documents.append(document)

    for document in pending_documents:
        document.save()

        AuditLog.record(
            organization=organization,
            user=request.user,
            action='create',
            model_name='Document',
            record_id=document.pk,
            new_values={
                'renewal_item_id': str(item.pk),
                'original_filename': document.original_filename,
                'file_size': document.file_size,
            },
            description=f'Uploaded document: {document.original_filename}',
        )

    messages.success(
        request,
        f'{len(pending_documents)} document(s) uploaded successfully.',
    )

    return redirect(
        'tracker:item_detail',
        organization_id=organization.id,
        pk=item.pk,
    )


@login_required
def document_download(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    document = get_object_or_404(
        Document.objects.select_related('renewal_item', 'renewal_item__category'),
        pk=pk,
        renewal_item__organization=organization,
    )

    if not can_access_category(
        request.user, organization, document.renewal_item.category
    ):
        raise PermissionDenied

    if not document.file:
        raise PermissionDenied

    return FileResponse(
        document.file.open('rb'),
        as_attachment=True,
        filename=document.original_filename,
        content_type='application/octet-stream',
    )


@login_required
@require_POST
def document_delete(request, organization_id, pk):
    organization = get_object_or_404(
        get_accessible_organizations(request.user),
        pk=organization_id,
    )

    if not can_edit_items(request.user, organization):
        raise PermissionDenied

    document = get_object_or_404(
        Document.objects.select_related('renewal_item', 'renewal_item__category'),
        pk=pk,
        renewal_item__organization=organization,
    )

    item = document.renewal_item

    if not can_access_category(request.user, organization, item.category):
        raise PermissionDenied

    AuditLog.record(
        organization=organization,
        user=request.user,
        action='delete',
        model_name='Document',
        record_id=document.pk,
        old_values={
            'renewal_item_id': str(item.pk),
            'original_filename': document.original_filename,
            'file_size': document.file_size,
        },
        description=f'Deleted document: {document.original_filename}',
    )

    document.file.delete(save=False)
    document.delete()

    messages.success(request, 'Document deleted successfully.')

    return redirect(
        'tracker:item_detail',
        organization_id=organization.id,
        pk=item.pk,
    )
