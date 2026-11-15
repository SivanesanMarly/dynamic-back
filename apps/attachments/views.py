from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from .models import Attachment
import os


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def delete_attachment(request, pk):
    try:
        attachment = Attachment.objects.get(id=pk)

        # Ensure the requesting user uploaded this attachment,
        # or is a staff/superuser.
        if attachment.uploaded_by != request.user and not (
            request.user.is_staff or request.user.is_superuser
        ):
            return Response(
                {"error": "You do not have permission to delete this attachment."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # delete physical file
        if attachment.file and os.path.isfile(attachment.file.path):
            os.remove(attachment.file.path)

        attachment.delete()

        return Response({"message": "Attachment deleted"}, status=status.HTTP_204_NO_CONTENT)

    except Attachment.DoesNotExist:
        return Response({"error": "Attachment not found"}, status=status.HTTP_404_NOT_FOUND)