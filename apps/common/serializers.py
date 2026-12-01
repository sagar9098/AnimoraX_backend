from apps.common import api_serializers as serializers

from .models import MediaAsset


class HealthCheckDataSerializer(serializers.Serializer):
    service = serializers.CharField()


class HealthCheckResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = HealthCheckDataSerializer()


class ReadinessDataSerializer(serializers.Serializer):
    service = serializers.CharField()
    database = serializers.CharField()
    cache = serializers.CharField()


class ReadinessResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = ReadinessDataSerializer()


class MediaIntentCreateSerializer(serializers.Serializer):
    purpose = serializers.ChoiceField(choices=MediaAsset.Purpose.choices)
    original_name = serializers.CharField(max_length=255)
    content_type = serializers.CharField(max_length=80)
    size = serializers.IntegerField(min_value=1)


class MediaAssetSerializer(serializers.ModelSerializer):
    download_path = serializers.SerializerMethodField()

    class Meta:
        model = MediaAsset
        fields = (
            "id",
            "purpose",
            "original_name",
            "content_type",
            "expected_size",
            "size",
            "status",
            "sha256",
            "safe_error_code",
            "expires_at",
            "uploaded_at",
            "scanned_at",
            "claimed_at",
            "download_path",
            "created_at",
        )

    def get_download_path(self, asset):
        if asset.status != MediaAsset.Status.CLEAN:
            return ""
        return f"/api/backend/uploads/{asset.id}/download/"
