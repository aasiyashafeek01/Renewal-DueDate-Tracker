import os

from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models

ALLOWED_DOCUMENT_EXTENSIONS = [
    'pdf',
    'jpg',
    'jpeg',
    'png',
    'gif',
    'webp',
    'bmp',
    'tif',
    'tiff',
]


class Document(models.Model):

    renewal_item = models.ForeignKey(
        'tracker.RenewalItem',
        on_delete=models.CASCADE,
        related_name='documents'
    )

    file = models.FileField(
        upload_to='renewal_documents/%Y/%m/',
        validators=[
            FileExtensionValidator(allowed_extensions=ALLOWED_DOCUMENT_EXTENSIONS)
        ],
    )

    original_filename = models.CharField(max_length=255)
    file_size = models.PositiveBigIntegerField(default=0)
    content_type = models.CharField(max_length=100, blank=True)

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_documents'
    )

    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at']
        indexes = [
            models.Index(
                fields=['renewal_item', '-uploaded_at'],
                name='idx_doc_item_uploaded',
            ),
        ]

    def save(self, *args, **kwargs):
        if self.file:
            if not self.original_filename:
                self.original_filename = os.path.basename(self.file.name)
            try:
                self.file_size = self.file.size or 0
            except (OSError, ValueError):
                pass
        super().save(*args, **kwargs)

    def __str__(self):
        return self.original_filename
