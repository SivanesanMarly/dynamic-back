from rest_framework import serializers
from apps.attachments.models import Attachment


class AttachmentSerializer(serializers.ModelSerializer):

    uploaded_by_name = serializers.SerializerMethodField()
    file = serializers.FileField(read_only=True)  # we generate this from Base64
    url = serializers.CharField(write_only=True, required=False)  # optional

    class Meta:
        model = Attachment
        fields = [
            "id",
            "file",
            "file_name",
            "file_size",
            "description",
            "uploaded_by",
            "uploaded_by_name",
            "uploaded_at",
            "url",
        ]
        read_only_fields = ["uploaded_by", "uploaded_at"]

    def get_uploaded_by_name(self, obj):
        if obj.uploaded_by:
            return obj.uploaded_by.get_full_name() or obj.uploaded_by.username
        return None