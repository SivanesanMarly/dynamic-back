import uuid
from datetime import datetime
import base64
import uuid
from django.core.files.base import ContentFile


def attachment_upload_path(instance, filename):

    ext = filename.split(".")[-1]

    new_filename = f"{uuid.uuid4()}.{ext}"

    today = datetime.today()

    return f"attachments/{today.year}/{today.month}/{new_filename}"


def base64_to_file(base64_string, file_name=None):
    if ";base64," in base64_string:
        format, data = base64_string.split(";base64,")
        ext = format.split("/")[-1]
    else:
        data = base64_string
        ext = "bin"

    file_name = file_name or f"{uuid.uuid4()}.{ext}"

    return ContentFile(base64.b64decode(data), name=file_name)