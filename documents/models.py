from django.conf import settings
from django.db import models


class Document(models.Model):

    renewal_item = models.ForeignKey(
        'tracker.RenewalItem',
        on_delete=models.CASCADE,
        related_name='documents'
    )

    file = models.FileField(
        upload_to='renewal_documents/%Y/%m/'
    )

    original_filename = models.CharField(max_length=255)

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_documents'
    )

    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.original_filename
