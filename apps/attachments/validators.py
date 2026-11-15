from django.core.exceptions import ValidationError

MAX_FILE_SIZE_MB = 10

ALLOWED_EXTENSIONS = [
    "pdf",
    "jpg",
    "jpeg",
    "png",
    "doc",
    "docx",
    "xls",
    "xlsx"
]


def validate_file_extension(file):
    ext = file.name.split(".")[-1].lower()

    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError("Unsupported file type.")


def validate_file_size(file):
    if file.size > MAX_FILE_SIZE_MB * 1024 * 1024:
        raise ValidationError(
            f"File size cannot exceed {MAX_FILE_SIZE_MB}MB"
        )