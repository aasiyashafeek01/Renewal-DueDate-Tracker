
from django.urls import path

from . import views

app_name = 'documents'

urlpatterns = [
    path(
        'organizations/<int:organization_id>/items/<uuid:item_pk>/upload/',
        views.document_upload,
        name='document_upload',
    ),
    path(
        'organizations/<int:organization_id>/<int:pk>/download/',
        views.document_download,
        name='document_download',
    ),
    path(
        'organizations/<int:organization_id>/<int:pk>/delete/',
        views.document_delete,
        name='document_delete',
    ),
]
