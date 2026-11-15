from django.db import models
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType

from .validators import validate_file_extension, validate_file_size
from .utils import attachment_upload_path


class Attachment(models.Model):

    file = models.FileField(
        upload_to=attachment_upload_path,
        validators=[validate_file_extension, validate_file_size]
    )

    file_name = models.CharField(max_length=255, blank=True)
    file_size = models.PositiveIntegerField(help_text="File size in bytes", blank=True)
    mime_type = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL
    )

    uploaded_at = models.DateTimeField(auto_now_add=True)

    # Generic relation
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()

    content_object = GenericForeignKey("content_type", "object_id")

    # Soft delete
    is_deleted = models.BooleanField(default=False)

    class Meta:
        db_table = "attachments"
        ordering = ["-uploaded_at"]

    def save(self, *args, **kwargs):

        if not self.file_name and self.file:
            self.file_name = self.file.name
            self.file_size = self.file.size

            # Detect MIME type
            import mimetypes
            self.mime_type = mimetypes.guess_type(self.file.name)[0] or 'application/octet-stream'

        super().save(*args, **kwargs)

    def __str__(self):
        return self.file_name or "Attachment"