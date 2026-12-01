from urllib.parse import urlparse

from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.common import api_serializers as serializers
from apps.common.api_cache import cached_read

from .api import AdminResource, EnvelopeMixin
from .models import PageSEO


class PageSEOSerializer(serializers.ModelSerializer):
    class Meta:
        model = PageSEO
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate_path(self, value):
        import re

        if not re.fullmatch(r"/(?:[a-z0-9_-]+/?)*", value) or value.startswith(
            (
                "/admin",
                "/workspace",
                "/seller",
                "/account",
                "/api",
                "/checkout",
                "/cart",
                "/delivery",
            )
        ):
            raise serializers.ValidationError(
                "Choose a public page path without a query or fragment."
            )
        normalized = value.rstrip("/") or "/"
        existing = PageSEO.objects.filter(path=normalized)
        if self.instance:
            existing = existing.exclude(pk=self.instance.pk)
        if existing.exists():
            raise serializers.ValidationError(
                "SEO settings already exist for this page."
            )
        return normalized

    def validate(self, attrs):
        for field in ("canonical_url", "image_url"):
            value = attrs.get(field)
            if value:
                parsed = urlparse(value)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username:
                    raise serializers.ValidationError(
                        {field: "Use a public HTTPS URL."}
                    )
        return attrs


class PageSEOAdminViewSet(AdminResource):
    serializer_class = PageSEOSerializer
    queryset = PageSEO.objects.all()
    search_fields = ("path", "title")


class SEOQuerySerializer(serializers.Serializer):
    path = serializers.CharField(max_length=255)


@cached_read(get="seo")
class PublicSEOView(EnvelopeMixin, GenericAPIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = SEOQuerySerializer

    def get(self, request):
        form = self.get_serializer(data=request.query_params)
        form.is_valid(raise_exception=True)
        row = PageSEO.objects.filter(
            path=form.validated_data["path"].rstrip("/") or "/"
        ).first()
        return Response(PageSEOSerializer(row).data if row else None)
