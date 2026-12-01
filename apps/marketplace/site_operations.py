from urllib.parse import urlsplit

from django.db import transaction
from django.db.models import F
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common import api_serializers as serializers
from apps.common.api_cache import cached_read

from .api import AdminResource, EnvelopeMixin
from .customer_communications import SubscriptionThrottle
from .models import AnalyticsIntegration, BusinessSettings, ErrorRoute


class AnalyticsSerializer(serializers.ModelSerializer):
    class Meta:
        model = AnalyticsIntegration
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        import re

        provider = attrs.get("provider", getattr(self.instance, "provider", ""))
        code = attrs.get("tracking_id", getattr(self.instance, "tracking_id", ""))
        patterns = {
            "ga4": r"G-[A-Z0-9]{4,30}",
            "meta": r"[0-9]{5,30}",
            "clarity": r"[a-zA-Z0-9]{4,30}",
        }
        if provider not in patterns or not re.fullmatch(patterns[provider], code):
            raise serializers.ValidationError(
                {"tracking_id": "Enter a valid tracking ID for the selected provider."}
            )
        return attrs


class AnalyticsAdminViewSet(AdminResource):
    permission_classes = (IsUnrestrictedAdmin,)
    queryset = AnalyticsIntegration.objects.all()
    serializer_class = AnalyticsSerializer
    search_fields = ("name", "tracking_id")


@cached_read(list="analytics_config", retrieve="analytics_config")
class AnalyticsPublicViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    queryset = AnalyticsIntegration.objects.filter(is_active=True)
    serializer_class = AnalyticsSerializer


def validate_local_path(path, *, allow_query=False):
    parsed = urlsplit(path)
    if (
        not path.startswith("/")
        or path.startswith("//")
        or "\\" in path
        or parsed.scheme
        or parsed.netloc
        or parsed.fragment
        or (parsed.query and not allow_query)
        or any(part in {".", ".."} for part in parsed.path.split("/"))
        or any(ord(c) < 32 for c in path)
    ):
        raise serializers.ValidationError("Use a local absolute page path.")
    if parsed.path.startswith(
        (
            "/api",
            "/admin",
            "/workspace",
            "/_next",
            "/guest",
            "/account",
            "/seller",
            "/delivery",
        )
    ):
        raise serializers.ValidationError(
            "Private and API paths cannot use public redirect rules."
        )
    return path


class ErrorRouteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ErrorRoute
        fields = "__all__"
        read_only_fields = ("hit_count", "last_seen_at", "created_at", "updated_at")

    def validate_path(self, value):
        return validate_local_path(value)

    def validate_redirect_to(self, value):
        return validate_local_path(value, allow_query=True) if value else value

    def validate(self, attrs):
        source = attrs.get("path", getattr(self.instance, "path", ""))
        destination = attrs.get(
            "redirect_to", getattr(self.instance, "redirect_to", "")
        )
        active = attrs.get("is_active", getattr(self.instance, "is_active", False))
        if active and not destination:
            raise serializers.ValidationError(
                {"redirect_to": "An active redirect needs a destination."}
            )
        target = urlsplit(destination).path
        seen = {source}
        for _ in range(20):
            if not target:
                return attrs
            if target in seen:
                raise serializers.ValidationError("This redirect would create a loop.")
            seen.add(target)
            following = ErrorRoute.objects.filter(path=target, is_active=True).first()
            target = urlsplit(following.redirect_to).path if following else ""
        raise serializers.ValidationError("The redirect chain is too long.")


class ErrorRouteAdminViewSet(AdminResource):
    permission_classes = (IsUnrestrictedAdmin,)
    queryset = ErrorRoute.objects.all()
    serializer_class = ErrorRouteSerializer
    search_fields = ("path", "redirect_to")

    def save_rule(self, serializer):
        with transaction.atomic():
            BusinessSettings.objects.get_or_create(pk=1)
            BusinessSettings.objects.select_for_update().get(pk=1)
            serializer.validate(serializer.validated_data)
            serializer.save()

    def perform_create(self, serializer):
        self.save_rule(serializer)

    def perform_update(self, serializer):
        self.save_rule(serializer)


class ResolvePathSerializer(serializers.Serializer):
    path = serializers.CharField(max_length=500)

    def validate_path(self, value):
        return validate_local_path(value)


@cached_read(get="redirect_lookup")
class ErrorRouteResolveView(EnvelopeMixin, APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = ResolvePathSerializer

    def get(self, request):
        serializer = self.serializer_class(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        row = ErrorRoute.objects.filter(
            path=serializer.validated_data["path"], is_active=True
        ).first()
        return Response(
            {"location": row.redirect_to, "status_code": row.status_code}
            if row
            else None
        )


class ErrorVisitView(EnvelopeMixin, APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = ResolvePathSerializer
    throttle_classes = (SubscriptionThrottle,)

    def post(self, request):
        from django.utils import timezone

        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        row, _ = ErrorRoute.objects.get_or_create(
            path=serializer.validated_data["path"]
        )
        ErrorRoute.objects.filter(pk=row.pk).update(
            hit_count=F("hit_count") + 1, last_seen_at=timezone.now()
        )
        return Response({"recorded": True}, status=202)
