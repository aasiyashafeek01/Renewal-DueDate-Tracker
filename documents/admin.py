
from django.contrib import admin
from .models import Document


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = (
        'original_filename',
        'renewal_item',
        'file_size',
        'uploaded_by',
        'uploaded_at',
    )

    search_fields = (
        'original_filename',
        'renewal_item__item_name',
    )

    list_filter = ('uploaded_at',)

    readonly_fields = ('file_size', 'uploaded_at')
