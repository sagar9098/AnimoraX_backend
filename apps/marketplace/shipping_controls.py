from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers
from apps.common.db_locks import row_lock_options
from apps.shipping.models import Shipment

from .api import AdminResource, EnvelopeMixin
from .models import CategoryShippingRate, DeliveryEstimateChange


class CategoryShippingSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryShippingRate
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")
        extra_kwargs = {"seller": {"required": False}}
        validators = []

    def validate(self, attrs):
        request = self.context["request"]
        if not IsAdmin().has_permission(request, self.context["view"]):
            if attrs.get("seller", request.user).pk != request.user.pk:
                raise PermissionDenied("Choose your own store.")
            attrs["seller"] = request.user
        elif not attrs.get("seller", getattr(self.instance, "seller", None)):
            raise ValidationError({"seller": "Choose a store."})
        code = attrs.get("currency", getattr(self.instance, "currency", ""))
        if len(code) != 3 or not code.isalpha() or code != code.upper():
            raise ValidationError(
                {"currency": "Use an uppercase three-letter currency code."}
            )
        seller = attrs.get("seller", getattr(self.instance, "seller", None))
        category = attrs.get("category", getattr(self.instance, "category", None))
        duplicate = CategoryShippingRate.objects.filter(
            seller=seller, category=category, currency=code
        )
        if self.instance:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise ValidationError(
                "A shipping rate already exists for this store, category and currency."
            )
        return attrs


class CategoryShippingViewSet(AdminResource):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = CategoryShippingSerializer
    search_fields = ("category__name", "currency")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return CategoryShippingRate.objects.none()
        qs = CategoryShippingRate.objects.select_related("category")
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(seller=self.request.user)
        )


class EstimateSerializer(serializers.Serializer):
    estimated_delivery_at = serializers.DateTimeField()
    reason = serializers.CharField(min_length=3, max_length=500)
    idempotency_key = serializers.CharField(max_length=128)

    def validate_estimated_delivery_at(self, value):
        if value <= timezone.now() or value > timezone.now() + timedelta(days=365):
            raise ValidationError("Choose a future delivery estimate within one year.")
        return value


class DeliveryEstimateView(EnvelopeMixin, APIView):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = EstimateSerializer

    @transaction.atomic
    def post(self, request, shipment_id):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        shipment = get_object_or_404(
            Shipment.objects.select_for_update(**row_lock_options()).select_related(
                "seller_order"
            ),
            pk=shipment_id,
        )
        if (
            shipment.seller_order.seller_id != request.user.pk
            and not IsAdmin().has_permission(request, self)
        ):
            raise PermissionDenied("Choose a shipment from your store.")
        data = serializer.validated_data
        previous = DeliveryEstimateChange.objects.filter(
            idempotency_key=data["idempotency_key"]
        ).first()
        if previous:
            if (
                previous.shipment_id != shipment.pk
                or previous.actor_id != request.user.pk
                or previous.estimated_delivery_at != data["estimated_delivery_at"]
                or previous.reason != data["reason"]
            ):
                raise ValidationError("This estimate request key was already used.")
            return Response(
                {
                    "id": previous.pk,
                    "estimated_delivery_at": previous.estimated_delivery_at,
                }
            )
        if shipment.status in {"delivered", "cancelled", "failed"}:
            raise ValidationError("A completed shipment cannot be rescheduled.")
        change = DeliveryEstimateChange.objects.create(
            shipment=shipment,
            actor=request.user,
            previous_estimate=shipment.estimated_delivery_at,
            **data,
        )
        shipment.estimated_delivery_at = data["estimated_delivery_at"]
        shipment.save(update_fields=("estimated_delivery_at", "updated_at"))
        return Response(
            {"id": change.pk, "estimated_delivery_at": change.estimated_delivery_at},
            status=201,
        )
