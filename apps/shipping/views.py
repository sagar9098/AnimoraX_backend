import time
import uuid

from django.db import IntegrityError, transaction
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from apps.accounts.permissions import IsAdmin, IsCustomer, IsSeller
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common import api_serializers as serializers

from .models import (
    Shipment,
    ShippingProvider,
    ShippingProviderAttempt,
    ShippingProviderRule,
    ShippingServiceArea,
)
from .providers.registry import registry
from .serializers import (
    ShipmentCreateSerializer,
    ShipmentReselectSerializer,
    ShipmentSerializer,
    ShippingProviderAttemptSerializer,
    ShippingProviderRuleSerializer,
    ShippingProviderSerializer,
    ShippingQuoteRequestSerializer,
    ShippingQuoteSerializer,
    ShippingServiceAreaSerializer,
)
from .services.delivery_verification import issue_delivery_code, verify_delivery_code
from .services.provider_selector import (
    NoShippingProviderAvailable,
    select_shipping_quote,
)
from .services.shipments import (
    ShipmentError,
    ShipmentOwnershipError,
    ShipmentUnavailable,
    cancel_shipment,
    create_shipment,
    refresh_tracking,
    reselect_shipment,
)
from .services.webhooks import (
    ShippingWebhookError,
    ShippingWebhookSignatureError,
    process_shipping_webhook,
)


class DeliveryCodeSerializer(serializers.Serializer):
    code = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=True)


class DeliveryVerificationMixin:
    @extend_schema(request=DeliveryCodeSerializer, responses=ShipmentSerializer)
    @action(detail=True, methods=("post",), url_path="verify-delivery")
    def verify_delivery(self, request, pk=None, **kwargs):
        serializer = DeliveryCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shipment = self.get_object()
        try:
            shipment = verify_delivery_code(
                shipment_id=shipment.id,
                actor=request.user,
                code=serializer.validated_data["code"],
                is_admin=isinstance(self, AdminShipmentViewSet),
            )
        except ShipmentError as error:
            _raise_shipment_error(error)
        return Response(
            {"status": "success", "data": self.get_serializer(shipment).data}
        )


class SuccessEnvelopeMixin:
    pagination_class = CataloguePageNumberPagination

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page or queryset, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response({"status": "success", "data": serializer.data})

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(self.get_object()).data,
            }
        )


class ShippingQuoteView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    serializer_class = ShippingQuoteRequestSerializer

    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            quote = select_shipping_quote(**serializer.validated_data)
        except (NoShippingProviderAvailable, ValueError) as error:
            raise ValidationError(
                {"shipping": "No shipping option is available for this request."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": ShippingQuoteSerializer(quote).data,
            },
            status=status.HTTP_201_CREATED,
        )


class AdminShippingModelViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsAdmin,)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            instance = serializer.save()
        except IntegrityError as error:
            raise ValidationError(
                {"shipping": "A conflicting shipping configuration exists."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(instance).data,
            },
            status=status.HTTP_201_CREATED,
        )


class ShippingProviderViewSet(AdminShippingModelViewSet):
    serializer_class = ShippingProviderSerializer
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = ("name", "code", "adapter_code")
    ordering_fields = ("priority", "name", "created_at")
    queryset = ShippingProvider.objects.all()

    def get_queryset(self):
        queryset = super().get_queryset()
        code = self.request.query_params.get("code", "").strip()
        return queryset.filter(code__iexact=code) if code else queryset

    @action(detail=False, methods=("get",), url_path="credential-schema")
    def credential_schema(self, request):
        from .credentials import schema

        return Response(
            {
                "status": "success",
                "data": {code: schema(code) for code in registry.codes()},
            }
        )

    @action(detail=True, methods=("post",), url_path="make-default")
    def make_default(self, request, pk=None, **kwargs):
        with transaction.atomic():
            provider = ShippingProvider.objects.select_for_update().get(
                pk=self.get_object().pk
            )
            if not provider.is_active:
                raise ValidationError(
                    {"provider": "Only an active provider can be the global default."}
                )
            ShippingProvider.objects.filter(is_global_default=True).exclude(
                pk=provider.pk
            ).update(is_global_default=False)
            if not provider.is_global_default:
                provider.is_global_default = True
                provider.save(update_fields=("is_global_default", "updated_at"))
        return Response(
            {"status": "success", "data": self.get_serializer(provider).data}
        )

    @action(detail=True, methods=("post",), url_path="test-connection")
    def test_connection(self, request, pk=None, **kwargs):
        provider = self.get_object()
        started = time.monotonic()
        error_code = ""
        healthy = False
        try:
            healthy = registry.get(provider.adapter_code).check_health(provider)
            if healthy is None:
                error_code = "health_probe_not_configured"
            elif not healthy:
                error_code = "health_check_failed"
        except Exception as error:
            error_code = getattr(error, "code", "provider_error")
        provider.health_status = (
            ShippingProvider.Health.UNKNOWN
            if healthy is None
            else ShippingProvider.Health.HEALTHY
            if healthy
            else ShippingProvider.Health.DOWN
        )
        provider.last_health_checked_at = timezone.now()
        provider.last_health_error_code = error_code
        provider.save(
            update_fields=(
                "health_status",
                "last_health_checked_at",
                "last_health_error_code",
                "updated_at",
            )
        )
        ShippingProviderAttempt.objects.create(
            request_id=uuid.uuid4(),
            provider=provider,
            kind=ShippingProviderAttempt.Kind.HEALTH,
            outcome=(
                ShippingProviderAttempt.Outcome.SELECTED
                if healthy
                else ShippingProviderAttempt.Outcome.ERROR
            ),
            safe_error_code=error_code,
            selection_reason="admin_test_connection",
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        return Response(
            {
                "status": "success",
                "data": {
                    "healthy": healthy,
                    "error_code": error_code,
                },
            }
        )


class ShippingProviderRuleViewSet(AdminShippingModelViewSet):
    serializer_class = ShippingProviderRuleSerializer
    queryset = ShippingProviderRule.objects.select_related(
        "provider",
        "warehouse",
        "seller",
    )


class ShippingServiceAreaViewSet(AdminShippingModelViewSet):
    serializer_class = ShippingServiceAreaSerializer
    queryset = ShippingServiceArea.objects.select_related("provider")


class ShippingProviderAttemptViewSet(
    SuccessEnvelopeMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsAdmin,)
    serializer_class = ShippingProviderAttemptSerializer
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = (
        "provider__code",
        "safe_error_code",
        "selection_reason",
    )
    ordering_fields = ("created_at", "duration_ms", "outcome")
    queryset = ShippingProviderAttempt.objects.select_related(
        "provider",
        "warehouse",
        "seller",
    )


def _raise_shipment_error(error):
    if isinstance(error, ShipmentOwnershipError):
        raise PermissionDenied(str(error)) from error
    if isinstance(error, ShipmentUnavailable):
        exception = APIException(str(error))
        exception.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        raise exception from error
    raise ValidationError({"shipment": str(error)}) from error


class ShipmentQuerysetMixin:
    serializer_class = ShipmentSerializer

    def base_queryset(self):
        return Shipment.objects.select_related(
            "provider",
            "seller_order__order",
            "seller_order__seller",
            "seller_order__warehouse",
        ).prefetch_related("tracking_events")


class SellerShipmentViewSet(
    DeliveryVerificationMixin,
    ShipmentQuerysetMixin,
    SuccessEnvelopeMixin,
    mixins.CreateModelMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsSeller,)
    queryset = Shipment.objects.none()

    def get_queryset(self):
        shipments = self.base_queryset().filter(seller_order__seller=self.request.user)
        if "seller_order" in self.request.query_params:
            order_id = serializers.UUIDField().run_validation(
                self.request.query_params["seller_order"]
            )
            shipments = shipments.filter(seller_order_id=order_id)
        return shipments

    def create(self, request, *args, **kwargs):
        serializer = ShipmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            shipment, created = create_shipment(
                seller=request.user,
                seller_order_id=serializer.validated_data["seller_order"],
                idempotency_key=serializer.validated_data["idempotency_key"],
            )
        except ShipmentError as error:
            _raise_shipment_error(error)
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(shipment).data,
            },
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )

    @action(detail=True, methods=("post",))
    def cancel(self, request, pk=None, **kwargs):
        try:
            shipment, _ = cancel_shipment(
                shipment=self.get_object(),
                actor=request.user,
            )
        except ShipmentError as error:
            _raise_shipment_error(error)
        return Response(
            {"status": "success", "data": self.get_serializer(shipment).data}
        )

    @action(detail=True, methods=("post",), url_path="refresh-tracking")
    def refresh_tracking(self, request, pk=None, **kwargs):
        try:
            shipment, _, _ = refresh_tracking(shipment=self.get_object())
        except ShipmentError as error:
            _raise_shipment_error(error)
        return Response(
            {"status": "success", "data": self.get_serializer(shipment).data}
        )


class CustomerShipmentViewSet(
    ShipmentQuerysetMixin,
    SuccessEnvelopeMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsCustomer,)
    queryset = Shipment.objects.none()

    def get_queryset(self):
        return self.base_queryset().filter(seller_order__order__user=self.request.user)

    @extend_schema(
        request=None,
        responses=inline_serializer(
            name="CustomerDeliveryCode",
            fields={
                "code": serializers.CharField(),
                "expires_at": serializers.DateTimeField(),
            },
        ),
    )
    @action(detail=True, methods=("post",), url_path="delivery-code")
    def delivery_code(self, request, pk=None, **kwargs):
        shipment = self.get_object()
        try:
            result = issue_delivery_code(shipment_id=shipment.id, customer=request.user)
        except ShipmentError as error:
            _raise_shipment_error(error)
        response = Response({"status": "success", "data": result})
        response["Cache-Control"] = "no-store"
        return response


class AdminShipmentViewSet(
    DeliveryVerificationMixin,
    ShipmentQuerysetMixin,
    SuccessEnvelopeMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsAdmin,)
    queryset = Shipment.objects.none()

    def get_queryset(self):
        return self.base_queryset()

    @action(detail=True, methods=("post",))
    def reselect(self, request, pk=None, **kwargs):
        serializer = ShipmentReselectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            shipment, _ = reselect_shipment(
                shipment_id=pk,
                **serializer.validated_data,
            )
        except (Shipment.DoesNotExist, ShippingProvider.DoesNotExist) as error:
            from rest_framework.exceptions import NotFound

            raise NotFound("Shipment or provider does not exist.") from error
        except ShipmentError as error:
            _raise_shipment_error(error)
        return Response(
            {"status": "success", "data": self.get_serializer(shipment).data}
        )

    @action(detail=True, methods=("post",))
    def cancel(self, request, pk=None, **kwargs):
        try:
            shipment, _ = cancel_shipment(
                shipment=self.get_object(),
                actor=request.user,
            )
        except ShipmentError as error:
            _raise_shipment_error(error)
        return Response(
            {"status": "success", "data": self.get_serializer(shipment).data}
        )


class ShippingWebhookView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={
            200: inline_serializer(
                name="ShippingWebhookAcknowledgement",
                fields={
                    "status": serializers.CharField(),
                    "data": serializers.DictField(),
                },
            )
        },
    )
    def post(self, request, provider_code):
        try:
            event, created = process_shipping_webhook(
                provider_code=provider_code,
                raw_body=request.body,
                signature=request.headers.get("X-Shipping-Signature", ""),
                headers=request.headers,
                path=request.path,
                event_id=request.headers.get("X-Shipping-Event-Id", ""),
            )
        except ShippingWebhookSignatureError as error:
            raise PermissionDenied(str(error)) from error
        except ShippingWebhookError as error:
            raise ValidationError({"webhook": str(error)}) from error
        return Response(
            {
                "status": "success",
                "data": {
                    "event_id": event.event_id,
                    "event_status": event.status,
                    "created": created,
                },
            }
        )
