from datetime import date
import os
import tempfile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from tracker.models import AuditLog
from accounts.models import User
from organizations.models import (
    MembershipCategoryPermission,
    Organization,
    OrganizationMembership,
)
from tracker.models import Category, RenewalItem
from .models import Document


class DocumentModelTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(username='docuser', password='Password123!')
        self.org = Organization.objects.create(name='Doc Org', code='DOCORG', created_by=self.user)
        self.cat = Category.objects.create(organization=self.org, name='Permits')
        self.item = RenewalItem.objects.create(
            organization=self.org,
            category=self.cat,
            item_name='Trade Permit',
            due_date=date(2027, 3, 1),
            created_by=self.user,
        )

    def test_allowed_pdf_extension_passes_validation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with self.settings(MEDIA_ROOT=tmpdir):
                doc = Document(
                    renewal_item=self.item,
                    file=SimpleUploadedFile('permit.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
                    original_filename='permit.pdf',
                    content_type='application/pdf',
                    uploaded_by=self.user,
                )
                doc.full_clean()
                doc.save()
                self.assertGreater(doc.file_size, 0)

    def test_disallowed_extension_fails_validation(self):
        doc = Document(
            renewal_item=self.item,
            file=SimpleUploadedFile('script.exe', b'MZ', content_type='application/octet-stream'),
            original_filename='script.exe',
            uploaded_by=self.user,
        )
        with self.assertRaises(ValidationError) as ctx:
            doc.full_clean()
        self.assertIn('file', ctx.exception.message_dict)


class DocumentViewTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user(
            username='doc_admin',
            password='Password123!',
        )
        self.regular = User.objects.create_user(
            username='doc_regular',
            password='Password123!',
        )
        self.viewer = User.objects.create_user(
            username='doc_viewer',
            password='Password123!',
        )

        self.org = Organization.objects.create(
            name='Document Company',
            code='DOCCOMP',
            created_by=self.admin,
        )

        for user, role in [
            (self.admin, 'company_admin'),
            (self.regular, 'regular_user'),
            (self.viewer, 'viewer'),
        ]:
            OrganizationMembership.objects.create(
                organization=self.org,
                user=user,
                role=role,
            )

        self.category = Category.objects.create(
            organization=self.org,
            name='Permits',
        )

        self.other_category = Category.objects.create(
            organization=self.org,
            name='Restricted Tax',
        )

        for role_user in (self.regular, self.viewer):
            membership = OrganizationMembership.objects.get(
                organization=self.org,
                user=role_user,
            )
            MembershipCategoryPermission.objects.create(
                membership=membership,
                category=self.category,
                granted_by=self.admin,
            )

        self.item = RenewalItem.objects.create(
            organization=self.org,
            category=self.category,
            item_name='Trade Permit',
            due_date=date(2027, 3, 1),
            created_by=self.admin,
        )

        self.other_item = RenewalItem.objects.create(
            organization=self.org,
            category=self.other_category,
            item_name='Tax Filing',
            due_date=date(2027, 4, 1),
            created_by=self.admin,
        )

        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

        self._media_settings = self.settings(MEDIA_ROOT=self.temp_dir.name)
        self._media_settings.enable()
        self.addCleanup(self._media_settings.disable)

    def create_document(self):
        document = Document(
            renewal_item=self.item,
            file=SimpleUploadedFile(
                'permit.pdf',
                b'%PDF-1.4 test document',
                content_type='application/pdf',
            ),
            original_filename='permit.pdf',
            uploaded_by=self.admin,
        )
        document.save()
        return document

    def test_regular_user_can_upload_document(self):
        self.client.force_login(self.regular)

        with self.settings(MEDIA_ROOT=self.temp_dir.name):
            response = self.client.post(
                reverse(
                    'documents:document_upload',
                    args=[self.org.id, self.item.pk],
                ),
                {
                    'files': [
                        SimpleUploadedFile(
                            'permit.pdf',
                            b'%PDF-1.4 test document',
                            content_type='application/pdf',
                        ),
                        SimpleUploadedFile(
                            'permit.jpg',
                            b'fake image content',
                            content_type='image/jpeg',
                        ),
                    ]
                },
            )

            self.assertEqual(response.status_code, 302)
            self.assertEqual(
                Document.objects.filter(renewal_item=self.item).count(),
                2,
            )
            self.assertEqual(
                AuditLog.objects.filter(
                    model_name='Document',
                    action='create',
                ).count(),
                2,
            )

    def test_viewer_cannot_upload_document(self):
        self.client.force_login(self.viewer)

        response = self.client.post(
            reverse(
                'documents:document_upload',
                args=[self.org.id, self.item.pk],
            ),
            {
                'files': SimpleUploadedFile(
                    'permit.pdf',
                    b'%PDF-1.4 test',
                    content_type='application/pdf',
                )
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(Document.objects.count(), 0)

    def test_authorized_user_can_download_document(self):
        document = self.create_document()
        self.client.force_login(self.viewer)

        with self.settings(MEDIA_ROOT=self.temp_dir.name):
            response = self.client.get(
                reverse(
                    'documents:document_download',
                    args=[self.org.id, document.pk],
                )
            )

            self.assertEqual(response.status_code, 200)
            self.assertIn(
                'attachment',
                response['Content-Disposition'],
            )
            self.assertEqual(
                b''.join(response.streaming_content),
                b'%PDF-1.4 test document',
            )

    def test_user_cannot_download_another_organizations_document(self):
        other_org = Organization.objects.create(
            name='Other Document Company',
            code='OTHERDOC',
            created_by=self.admin,
        )
        other_category = Category.objects.create(
            organization=other_org,
            name='Other Permits',
        )
        other_item = RenewalItem.objects.create(
            organization=other_org,
            category=other_category,
            item_name='Other Permit',
            due_date=date(2027, 4, 1),
            created_by=self.admin,
        )

        document = Document.objects.create(
            renewal_item=other_item,
            file=SimpleUploadedFile(
                'other.pdf',
                b'%PDF-1.4 other',
                content_type='application/pdf',
            ),
            original_filename='other.pdf',
        )

        self.client.force_login(self.admin)

        response = self.client.get(
            reverse(
                'documents:document_download',
                args=[self.org.id, document.pk],
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_viewer_cannot_delete_document(self):
        document = self.create_document()
        self.client.force_login(self.viewer)

        response = self.client.post(
            reverse(
                'documents:document_delete',
                args=[self.org.id, document.pk],
            )
        )

        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            Document.objects.filter(pk=document.pk).exists()
        )

    def test_admin_can_delete_document(self):
        document = self.create_document()
        file_path = document.file.path
        self.client.force_login(self.admin)

        with self.settings(MEDIA_ROOT=self.temp_dir.name):
            response = self.client.post(
                reverse(
                    'documents:document_delete',
                    args=[self.org.id, document.pk],
                )
            )

            self.assertEqual(response.status_code, 302)
            self.assertFalse(
                Document.objects.filter(pk=document.pk).exists()
            )
            self.assertFalse(os.path.exists(file_path))
            self.assertTrue(
                AuditLog.objects.filter(
                    model_name='Document',
                    action='delete',
                    record_id=str(document.pk),
                ).exists()
            )

    def create_other_document(self):
        document = Document(
            renewal_item=self.other_item,
            file=SimpleUploadedFile(
                'tax.pdf',
                b'%PDF-1.4 tax document',
                content_type='application/pdf',
            ),
            original_filename='tax.pdf',
            uploaded_by=self.admin,
        )
        document.save()
        return document

    def test_regular_user_cannot_upload_download_or_delete_unassigned_category_document(self):
        other_doc = self.create_other_document()
        self.client.force_login(self.regular)

        upload_get = self.client.get(
            reverse('documents:document_upload', args=[self.org.id, self.other_item.pk])
        )
        self.assertEqual(upload_get.status_code, 403)

        upload_post = self.client.post(
            reverse('documents:document_upload', args=[self.org.id, self.other_item.pk]),
            {
                'files': [
                    SimpleUploadedFile(
                        'unauth.pdf',
                        b'%PDF-1.4 unauth',
                        content_type='application/pdf',
                    )
                ]
            },
        )
        self.assertEqual(upload_post.status_code, 403)
        self.assertEqual(Document.objects.filter(renewal_item=self.other_item).count(), 1)

        download_resp = self.client.get(
            reverse('documents:document_download', args=[self.org.id, other_doc.pk])
        )
        self.assertEqual(download_resp.status_code, 403)

        delete_resp = self.client.post(
            reverse('documents:document_delete', args=[self.org.id, other_doc.pk])
        )
        self.assertEqual(delete_resp.status_code, 403)
        self.assertTrue(Document.objects.filter(pk=other_doc.pk).exists())

    def test_viewer_cannot_download_unassigned_category_document(self):
        other_doc = self.create_other_document()
        self.client.force_login(self.viewer)

        download_resp = self.client.get(
            reverse('documents:document_download', args=[self.org.id, other_doc.pk])
        )
        self.assertEqual(download_resp.status_code, 403)
