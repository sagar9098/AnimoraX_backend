from uuid import UUID

from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsAdmin, IsSeller
from apps.common import api_serializers as serializers

from .credentials import schema as carrier_schema
from .models import (
    ShippingAccount,
    ShippingLabel,
    ShippingMethod,
    ShippingProvider,
    ShippingRate,
    ShippingZone,
)
from .providers.base import ShippingProviderError
from .providers.registry import registry
from .serializers import CarrierCredentialsSerializer, ValidatedShippingModelSerializer
from .services.accounts import bind_account
from .services.labels import label_response
from .views import AdminShippingModelViewSet


class AccountSerializer(CarrierCredentialsSerializer, ValidatedShippingModelSerializer):
    def validate(self, attributes):
        if self.instance:
            for field in ("seller", "provider"):
                if field in attributes and attributes[field].pk != getattr(
                    self.instance, f"{field}_id"
                ):
                    raise serializers.ValidationError(
                        {
                            field: "Account ownership and carrier cannot change. "
                            "Create a new account."
                        }
                    )
        return super().validate(attributes)

    class Meta:
        model = ShippingAccount
        fields = (
            "id",
            "credentials",
            "credential_status",
            "credential_schema",
            "seller",
            "provider",
            "name",
            "credential_env_var",
            "webhook_secret_env_var",
            "is_active",
        )
        extra_kwargs = {
            "credential_env_var": {"write_only": True, "required": False},
            "webhook_secret_env_var": {"write_only": True},
        }


class ZoneSerializer(ValidatedShippingModelSerializer):
    class Meta:
        model = ShippingZone
        fields = "__all__"


class MethodSerializer(ValidatedShippingModelSerializer):
    class Meta:
        model = ShippingMethod
        fields = "__all__"


class RateSerializer(ValidatedShippingModelSerializer):
    class Meta:
        model = ShippingRate
        fields = "__all__"


class StoreShippingViewSet(AdminShippingModelViewSet):
    permission_classes = (IsAuthenticated,)
    owner_path = "seller"

    def is_admin(self):
        return IsAdmin().has_permission(self.request, self)

    def get_permissions(self):
        return (
            [IsAuthenticated()]
            if self.action == "metadata"
            else super().get_permissions()
        )

    def get_queryset(self):
        base = super().get_queryset().order_by("pk")
        if self.is_admin():
            seller = self.request.query_params.get("seller")
            if seller:
                try:
                    base = base.filter(**{self.owner_path: UUID(seller)})
                except ValueError:
                    return base.none()
            return base
        if not IsSeller().has_permission(self.request, self):
            return base.none()
        return base.filter(**{self.owner_path: self.request.user})

    def get_serializer(self, *args, **kwargs):
        if "data" in kwargs and not self.is_admin():
            if not IsSeller().has_permission(self.request, self):
                from rest_framework.exceptions import PermissionDenied

                raise PermissionDenied()
            data = kwargs["data"].copy()
            if self.owner_path == "seller":
                data["seller"] = self.request.user.pk
            kwargs["data"] = data
        serializer = super().get_serializer(*args, **kwargs)
        if (
            "data" in kwargs
            and not self.is_admin()
            and self.owner_path == "method__seller"
        ):
            serializer.fields["method"].queryset = ShippingMethod.objects.filter(
                seller=self.request.user
            )
        return serializer


class ShippingAccountViewSet(StoreShippingViewSet):
    queryset = ShippingAccount.objects.all()
    serializer_class = AccountSerializer

    @action(detail=True, methods=("post",), url_path="test-connection")
    def test_connection(self, request, pk=None, **kwargs):
        account = self.get_object()
        try:
            provider = bind_account(account.provider, account.seller_id, account)
            adapter = registry.get(provider.adapter_code)
            healthy = adapter.check_health(provider)
            if healthy is None:
                raise ShippingProviderError("health_probe_not_configured")
            if not healthy:
                raise serializers.ValidationError({"shipping": "Connection failed."})
        except ShippingProviderError as error:
            if error.code == "health_probe_not_configured":
                raise serializers.ValidationError(
                    {
                        ("shipping"): (
                            "Connection not verified. Configure an authenticated health"
                            " endpoint first."
                        )
                    }
                ) from error
            raise serializers.ValidationError(
                {"shipping": "The store carrier connection could not be verified."}
            ) from error
        except Exception as error:
            raise serializers.ValidationError(
                {"shipping": "The store carrier connection could not be verified."}
            ) from error
        return Response({"status": "success", "data": {"healthy": True}})


class ShippingZoneViewSet(StoreShippingViewSet):
    queryset = ShippingZone.objects.all()
    serializer_class = ZoneSerializer


class ShippingMethodViewSet(StoreShippingViewSet):
    queryset = ShippingMethod.objects.all()
    serializer_class = MethodSerializer


class ShippingRateViewSet(StoreShippingViewSet):
    queryset = ShippingRate.objects.all()
    serializer_class = RateSerializer
    owner_path = "method__seller"


class StoreProviderList(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(responses=OpenApiTypes.OBJECT, description="List active carriers.")
    def get(self, request):
        return Response(
            {
                "status": "success",
                "data": list(
                    {
                        "id": row.pk,
                        "name": row.name,
                        "code": row.code,
                        "adapter_code": row.adapter_code,
                        "credential_schema": carrier_schema(row.adapter_code),
                    }
                    for row in ShippingProvider.objects.filter(is_active=True)
                ),
            }
        )


class ShippingLabelDownload(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        responses={(200, "application/pdf"): OpenApiTypes.BINARY},
        description="Download a shipping label for an accessible order or return.",
    )
    def get(self, request, pk):
        labels = ShippingLabel.objects.all()
        if not IsAdmin().has_permission(request, self):
            labels = labels.filter(
                Q(shipment__seller_order__seller=request.user)
                | Q(shipment__seller_order__order__user=request.user)
                | Q(reverse_pickup__return_request__seller_order__seller=request.user)
                | Q(reverse_pickup__return_request__order__user=request.user)
            )
        return label_response(get_object_or_404(labels, pk=pk))
