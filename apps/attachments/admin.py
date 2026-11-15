from django.contrib import admin
from apps.core.admin import force_delete_selected
from .models import Attachment


@admin.register(Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    list_display = ["file_name", "mime_type", "file_size", "uploaded_by", "uploaded_at", "content_type", "object_id", "is_deleted"]
    list_filter = ["mime_type", "is_deleted", "uploaded_at", "content_type"]
    search_fields = ["file_name", "description", "uploaded_by__username"]
    raw_id_fields = ["uploaded_by", "content_type"]
    readonly_fields = ["uploaded_at", "file_size", "mime_type"]
    actions = [force_delete_selected]
