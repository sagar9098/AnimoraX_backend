import hashlib
import hmac

from django.conf import settings
from django.db.models import F
from django.utils import timezone
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.products.models import Product

from .models import ProductAnalyticsEvent


class ProductAnalyticsEventSerializer(serializers.Serializer):
    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.filter(status=Product.Status.APPROVED)
    )
    event_type = serializers.ChoiceField(
        choices=ProductAnalyticsEvent.EventType.choices
    )
    visitor_key = serializers.UUIDField(required=False)


class ProductAnalyticsEventView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = ProductAnalyticsEventSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        visitor_key = serializer.validated_data.get("visitor_key")
        if not user or not user.is_authenticated:
            if visitor_key is None:
                raise serializers.ValidationError(
                    {"visitor_key": "A visitor key is required."}
                )
            identity = f"visitor:{visitor_key}"
        else:
            identity = f"user:{user.pk}"
        visitor_hash = hmac.new(
            settings.SECRET_KEY.encode(),
            identity.encode(),
            hashlib.sha256,
        ).hexdigest()
        today = timezone.localdate()
        row, created = ProductAnalyticsEvent.objects.get_or_create(
            product=serializer.validated_data["product"],
            event_type=serializer.validated_data["event_type"],
            visitor_hash=visitor_hash,
            event_date=today,
        )
        if not created:
            ProductAnalyticsEvent.objects.filter(pk=row.pk).update(
                event_count=F("event_count") + 1
            )
        return Response({"status": "success"}, status=202)
