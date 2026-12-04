from datetime import date
import tempfile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from accounts.models import User
from organizations.models import Organization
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
