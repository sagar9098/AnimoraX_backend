import os

from django.db import IntegrityError, transaction
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.exceptions import (
    NotFound,
    PermissionDenied,
    ValidationError,
)
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from apps.accounts.permissions import IsAdmin, IsCustomer
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common import api_serializers as serializers

from .models import Payment, PaymentProvider
from .serializers import (
    PaymentCreateSerializer,
    PaymentProviderSerializer,
    PaymentRetrySerializer,
    PaymentSerializer,
    PaymentVerifySerializer,
    PublicPaymentConfigurationSerializer,
    RefundCreateSerializer,
    RefundSerializer,
)
from .services.processor import (
    PaymentError,
    PaymentGatewayUnavailable,
    PaymentOwnershipError,
    create_payment,
    create_refund,
    retry_payment,
    verify_payment,
)
from .services.webhooks import (
    WebhookError,
    WebhookSignatureError,
    process_webhook,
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


class PaymentViewSet(
    SuccessEnvelopeMixin,
    mixins.CreateModelMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsCustomer,)
    serializer_class = PaymentSerializer
    queryset = Payment.objects.none()

    def get_queryset(self):
        return (
            Payment.objects.filter(order__user=self.request.user)
            .select_related("provider", "order")
            .prefetch_related("transactions", "refunds")
        )

    def _raise_payment_error(self, error):
        if isinstance(error, PaymentOwnershipError):
            raise PermissionDenied(str(error)) from error
        if isinstance(error, PaymentGatewayUnavailable):
            from rest_framework.exceptions import APIException

            exception = APIException(str(error))
            exception.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            raise exception from error
        raise ValidationError({"payment": str(error)}) from error

    def create(self, request, *args, **kwargs):
        serializer = PaymentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            payment, created = create_payment(
                user=request.user,
                order_id=serializer.validated_data["order"],
                idempotency_key=serializer.validated_data["idempotency_key"],
                provider_code=serializer.validated_data.get("provider"),
            )
        except PaymentError as error:
            self._raise_payment_error(error)
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(payment).data,
            },
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )

    @action(detail=True, methods=("post",))
    def verify(self, request, pk=None, **kwargs):
        serializer = PaymentVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            payment, _ = verify_payment(
                user=request.user,
                payment_id=pk,
                **serializer.validated_data,
            )
        except PaymentError as error:
            self._raise_payment_error(error)
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(payment).data,
            }
        )

    @action(detail=True, methods=("post",))
    def retry(self, request, pk=None, **kwargs):
        serializer = PaymentRetrySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            payment, created = retry_payment(
                user=request.user,
                payment_id=pk,
                **serializer.validated_data,
            )
        except PaymentError as error:
            self._raise_payment_error(error)
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(payment).data,
            },
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )


class PaymentConfigurationView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    serializer_class = PublicPaymentConfigurationSerializer

    def get(self, request):
        def public_provider(provider):
            public_key = ""
            if (
                provider.adapter_code == PaymentProvider.Adapter.RAZORPAY
                and provider.key_id_env_var
            ):
                public_key = os.environ.get(provider.key_id_env_var, "")
            required = [
                provider.key_secret_env_var,
                provider.webhook_secret_env_var,
            ]
            if provider.adapter_code in {
                "bkash",
                "sslcommerz",
                "liqpay",
                "paytabs",
                "paytm",
                "senangpay",
            }:
                required = [provider.key_secret_env_var]
            if provider.adapter_code in {
                PaymentProvider.Adapter.RAZORPAY,
                PaymentProvider.Adapter.PAYPAL,
                PaymentProvider.Adapter.PHONEPE,
                PaymentProvider.Adapter.SSLCOMMERZ,
                PaymentProvider.Adapter.PAYTABS,
                PaymentProvider.Adapter.PAYMOB,
                PaymentProvider.Adapter.PAYTM,
                PaymentProvider.Adapter.LIQPAY,
                PaymentProvider.Adapter.SENANGPAY,
            }:
                required.append(provider.key_id_env_var)
            configured = all(name and os.environ.get(name) for name in required)
            if provider.adapter_code == PaymentProvider.Adapter.RAZORPAY:
                configured = configured and bool(public_key)
            if provider.adapter_code in {
                PaymentProvider.Adapter.STRIPE,
                PaymentProvider.Adapter.PAYPAL,
                PaymentProvider.Adapter.PHONEPE,
                PaymentProvider.Adapter.PAYSTACK,
                PaymentProvider.Adapter.FLUTTERWAVE,
                PaymentProvider.Adapter.MERCADOPAGO,
                PaymentProvider.Adapter.BKASH,
                PaymentProvider.Adapter.SSLCOMMERZ,
                PaymentProvider.Adapter.PAYTABS,
                PaymentProvider.Adapter.PAYMOB,
                PaymentProvider.Adapter.PAYTM,
                PaymentProvider.Adapter.LIQPAY,
                PaymentProvider.Adapter.SENANGPAY,
            }:
                configured = configured and bool(
                    provider.configuration.get("return_url")
                )
            countries = [
                str(value).upper()
                for value in provider.configuration.get("supported_countries", ())
            ]
            currencies = [
                str(value).upper()
                for value in provider.configuration.get("supported_currencies", ())
            ]
            if provider.adapter_code == PaymentProvider.Adapter.PHONEPE:
                countries = countries or ["IN"]
                currencies = currencies or ["INR"]
            return {
                "code": provider.code,
                "name": provider.name,
                "adapter_code": provider.adapter_code,
                "public_key": public_key,
                "supported_countries": countries,
                "supported_currencies": currencies,
                "is_default": provider.is_default,
                "enabled": configured,
            }

        providers = [
            public_provider(provider)
            for provider in PaymentProvider.objects.filter(is_active=True).exclude(
                adapter_code__in=("wallet", "internal_cash")
            )
        ]
        default_provider = next(
            (provider for provider in providers if provider["is_default"]),
            None,
        )
        from apps.marketplace.policies import business_settings

        if not business_settings().online_payment_enabled:
            providers = [{**provider, "enabled": False} for provider in providers]
            default_provider = next(
                (provider for provider in providers if provider["is_default"]), None
            )
        data = {
            "enabled": any(provider["enabled"] for provider in providers),
            "provider": default_provider,
            "providers": providers,
        }
        return Response({"status": "success", "data": data})


class PaymentWebhookView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={
            200: inline_serializer(
                name="PaymentWebhookAcknowledgement",
                fields={
                    "status": serializers.CharField(),
                    "data": serializers.DictField(),
                },
            )
        },
    )
    def post(self, request, provider_code):
        signature = (
            request.headers.get("X-Razorpay-Signature")
            or request.headers.get("Stripe-Signature")
            or request.headers.get("Phonepe-Checksum-Signature")
            or request.headers.get("PayPal-Transmission-Sig")
            or request.headers.get("Paystack-Signature")
            or request.headers.get("X-Paystack-Signature")
            or request.headers.get("Flutterwave-Signature")
            or request.headers.get("Verif-Hash")
            or request.headers.get("X-Signature")
            or request.headers.get("Authorization")
            or request.query_params.get("hmac")
            or ""
        )
        event_id = (
            request.headers.get("X-Razorpay-Event-Id")
            or request.headers.get("PayPal-Transmission-Id")
            or ""
        )
        try:
            event, created = process_webhook(
                provider_code=provider_code,
                raw_body=request.body,
                signature=signature,
                event_id=event_id,
                headers={
                    **dict(request.headers),
                    "X-Mp-Data-Id": request.query_params.get("data.id", ""),
                },
            )
        except WebhookSignatureError as error:
            raise PermissionDenied(str(error)) from error
        except WebhookError as error:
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


class AdminPaymentProviderViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = PaymentProviderSerializer
    queryset = PaymentProvider.objects.exclude(
        adapter_code__in=("wallet", "internal_cash")
    )

    def _save(self, serializer):
        with transaction.atomic():
            providers = PaymentProvider.objects.select_for_update()
            is_default = serializer.validated_data.get(
                "is_default",
                serializer.instance.is_default if serializer.instance else False,
            )
            if serializer.instance is None and not providers.exists():
                is_default = True
            if is_default:
                providers.exclude(
                    pk=serializer.instance.pk if serializer.instance else None
                ).update(is_default=False)
            return serializer.save(is_default=is_default)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            provider = self._save(serializer)
        except IntegrityError as error:
            raise ValidationError(
                {"provider": "A conflicting default provider exists."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(provider).data,
            },
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        serializer = self.get_serializer(
            self.get_object(),
            data=request.data,
            partial=partial,
        )
        serializer.is_valid(raise_exception=True)
        provider = self._save(serializer)
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(provider).data,
            }
        )


class AdminRefundView(GenericAPIView):
    permission_classes = (IsAdmin,)
    serializer_class = RefundCreateSerializer

    @extend_schema(
        request=RefundCreateSerializer,
        responses={201: RefundSerializer, 200: RefundSerializer},
    )
    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            refund, created = create_refund(
                actor=request.user,
                manual_reference=serializer.validated_data["manual_reference"],
                payment_id=serializer.validated_data["payment"],
                amount=serializer.validated_data["amount"],
                reason=serializer.validated_data["reason"],
                idempotency_key=serializer.validated_data["idempotency_key"],
            )
        except Payment.DoesNotExist as error:
            raise NotFound("Payment does not exist.") from error
        except PaymentError as error:
            if isinstance(error, PaymentGatewayUnavailable):
                from rest_framework.exceptions import APIException

                exception = APIException(str(error))
                exception.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
                raise exception from error
            raise ValidationError({"refund": str(error)}) from error
        return Response(
            {
                "status": "success",
                "data": RefundSerializer(refund).data,
            },
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )
