import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
from datetime import timedelta
from urllib.parse import urlsplit

from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.decorators import action
from rest_framework.exceptions import (
    AuthenticationFailed,
    PermissionDenied,
    ValidationError,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common import api_serializers as serializers
from apps.common.db_locks import row_lock_options
from apps.orders.models import Order
from apps.products.models import Product
from apps.products.serializers import PublicProductDetailSerializer

from .api import AdminResource, EnvelopeMixin
from .models import ERPConnection, ERPWebhookDelivery

SCOPES = {"orders:read", "products:read", "orders:webhook"}


def validate_webhook_url(value):
    if not value:
        return value
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or parsed.port not in {None, 443}
    ):
        raise ValidationError("Use a public HTTPS webhook URL on port 443.")
    try:
        addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
        if not addresses or any(
            not ipaddress.ip_address(address[4][0]).is_global for address in addresses
        ):
            raise ValueError
    except (OSError, ValueError) as error:
        raise ValidationError(
            "The webhook hostname must resolve only to public addresses."
        ) from error
    return value


class ERPSerializer(serializers.ModelSerializer):
    scopes = serializers.ListField(
        child=serializers.ChoiceField(choices=sorted(SCOPES)), allow_empty=False
    )

    class Meta:
        model = ERPConnection
        exclude = ("token_hash",)
        read_only_fields = (
            "key_prefix",
            "created_by",
            "last_used_at",
            "last_dispatched_at",
            "created_at",
            "updated_at",
        )

    def validate_webhook_url(self, value):
        return validate_webhook_url(value)

    def validate(self, attrs):
        url = attrs.get("webhook_url", getattr(self.instance, "webhook_url", ""))
        secret = attrs.get(
            "webhook_secret_env_var",
            getattr(self.instance, "webhook_secret_env_var", ""),
        )
        if secret and not re.fullmatch(r"[A-Z][A-Z0-9_]{2,127}", secret):
            raise ValidationError(
                {
                    "webhook_secret_env_var": (
                        "Use an environment-variable name, not a secret value."
                    )
                }
            )
        if url and not secret:
            raise ValidationError(
                {
                    "webhook_secret_env_var": (
                        "A signed webhook requires a server secret reference."
                    )
                }
            )
        return attrs


class ERPAdminViewSet(AdminResource):
    permission_classes = (IsUnrestrictedAdmin,)
    queryset = ERPConnection.objects.all()
    serializer_class = ERPSerializer
    search_fields = ("name", "key_prefix")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        prefix = secrets.token_hex(8)
        token = f"erp_{prefix}.{secrets.token_urlsafe(36)}"
        connection = serializer.save(
            created_by=request.user, key_prefix=prefix, token_hash=make_password(token)
        )
        return Response(
            {**self.get_serializer(connection).data, "token": token},
            status=201,
            headers={"Cache-Control": "private, no-store"},
        )

    @action(detail=True, methods=("post",))
    def rotate(self, request, pk=None, **kwargs):
        class EmptySerializer(serializers.Serializer):
            pass

        serializer = EmptySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        connection = self.get_object()
        token = f"erp_{connection.key_prefix}.{secrets.token_urlsafe(36)}"
        connection.token_hash = make_password(token)
        connection.save(update_fields=("token_hash", "updated_at"))
        return Response(
            {"token": token}, headers={"Cache-Control": "private, no-store"}
        )


class ERPPrincipal:
    is_authenticated = True
    is_active = True

    def __init__(self, connection):
        self.connection = connection
        self.pk = connection.pk


class ERPAuthentication(BaseAuthentication):
    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer erp_"):
            raise AuthenticationFailed("An ERP bearer token is required.")
        token = header[7:]
        if not 40 <= len(token) <= 256 or "." not in token:
            raise AuthenticationFailed("Invalid ERP token.")
        prefix = token.split(".", 1)[0][4:]
        connection = (
            ERPConnection.objects.filter(key_prefix=prefix, is_active=True)
            .select_related("created_by")
            .first()
        )
        if (
            not connection
            or not connection.created_by.is_active
            or not check_password(token, connection.token_hash)
        ):
            raise AuthenticationFailed("Invalid ERP token.")
        ERPConnection.objects.filter(pk=connection.pk).update(
            last_used_at=timezone.now()
        )
        return ERPPrincipal(connection), connection

    def authenticate_header(self, request):
        return "Bearer"


class ERPThrottle(SimpleRateThrottle):
    scope = "erp"
    rate = "120/min"

    def get_cache_key(self, request, view):
        return f"erp-request:{request.auth.pk}"


class ERPOrderSerializer(serializers.ModelSerializer):
    items = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = (
            "id",
            "order_number",
            "status",
            "currency",
            "subtotal",
            "discount_total",
            "tax_total",
            "shipping_total",
            "grand_total",
            "payment_method",
            "placed_at",
            "updated_at",
            "items",
        )

    def get_items(self, order) -> list[dict]:
        return [
            {
                "sku": item.variant_snapshot.get("sku", ""),
                "name": item.product_snapshot.get("name", ""),
                "quantity": str(item.quantity),
                "unit_price": str(item.unit_price),
                "tax": str(item.tax_amount),
                "total": str(item.total),
            }
            for seller in order.seller_orders.all()
            for item in seller.items.all()
        ]


class ERPReadViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    authentication_classes = (ERPAuthentication,)
    permission_classes = (IsAuthenticated,)
    throttle_classes = (ERPThrottle,)
    scope = "orders:read"
    serializer_class = ERPOrderSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return (
                Product.objects.none()
                if self.scope == "products:read"
                else Order.objects.none()
            )
        if self.scope not in self.request.auth.scopes:
            raise PermissionDenied("This ERP token does not grant this scope.")
        if self.scope == "products:read":
            return (
                Product.objects.filter(status="approved")
                .select_related("category", "brand", "base_unit", "seller")
                .prefetch_related("variants", "images", "translations")
            )
        return Order.objects.prefetch_related("seller_orders__items").order_by(
            "-placed_at"
        )


class ERPProductViewSet(ERPReadViewSet):
    scope = "products:read"
    serializer_class = PublicProductDetailSerializer


class ERPDeliverySerializer(serializers.ModelSerializer):
    class Meta:
        model = ERPWebhookDelivery
        exclude = ("payload",)


class ERPDeliveryAdminViewSet(AdminResource):
    permission_classes = (IsUnrestrictedAdmin,)
    queryset = ERPWebhookDelivery.objects.all()
    serializer_class = ERPDeliverySerializer
    http_method_names = ("get", "head", "options")


def enqueue_order_event(order_id):
    order = Order.objects.prefetch_related("seller_orders__items").get(pk=order_id)
    payload = {"event": "order.updated", "order": ERPOrderSerializer(order).data}
    for connection in ERPConnection.objects.filter(is_active=True).exclude(
        webhook_url=""
    ):
        if "orders:webhook" in connection.scopes:
            ERPWebhookDelivery.objects.get_or_create(
                event_key=f"{connection.pk}:{order.pk}:{order.updated_at.isoformat()}",
                defaults={
                    "connection": connection,
                    "order": order,
                    "next_attempt_at": timezone.now(),
                    "payload": payload,
                },
            )


def dispatch_erp_webhooks(limit=100):
    import http.client
    import ssl

    class PublicHTTPSConnection(http.client.HTTPSConnection):
        def connect(self):
            addresses = socket.getaddrinfo(
                self.host, self.port, type=socket.SOCK_STREAM
            )
            if not addresses or any(
                not ipaddress.ip_address(address[4][0]).is_global
                for address in addresses
            ):
                raise ValueError("non_public_address")
            # Connect directly to the checked IP while preserving TLS SNI and
            # hostname verification. A second DNS lookup cannot rebind the host.
            address = addresses[0]
            sock = socket.socket(address[0], address[1], address[2])
            try:
                sock.settimeout(self.timeout)
                sock.connect(address[4])
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
            except Exception:
                sock.close()
                raise

    sent = 0
    for _ in range(limit):
        with transaction.atomic():
            now = timezone.now()
            row = (
                ERPWebhookDelivery.objects.select_for_update(**row_lock_options())
                .filter(
                    Q(status__in=("pending", "failed"))
                    | Q(
                        status="processing",
                        processing_started_at__lt=now - timedelta(minutes=5),
                    ),
                    next_attempt_at__lte=now,
                    attempts__lt=5,
                    connection__is_active=True,
                )
                .select_related("connection")
                .order_by("next_attempt_at")
                .first()
            )
            if not row:
                break
            row.status = "processing"
            row.processing_started_at = now
            row.attempts += 1
            row.save()
        try:
            connection = row.connection
            validate_webhook_url(connection.webhook_url)
            secret = os.environ.get(connection.webhook_secret_env_var, "")
            if not secret:
                raise ValueError("missing_secret")
            payload = json.dumps(
                row.payload, default=str, separators=(",", ":")
            ).encode()
            timestamp = str(int(timezone.now().timestamp()))
            signature = hmac.new(
                secret.encode(), timestamp.encode() + b"." + payload, hashlib.sha256
            ).hexdigest()
            target = urlsplit(connection.webhook_url)
            client = PublicHTTPSConnection(
                target.hostname,
                port=443,
                timeout=10,
                context=ssl.create_default_context(),
            )
            try:
                client.request(
                    "POST",
                    (target.path or "/") + ("?" + target.query if target.query else ""),
                    body=payload,
                    headers={
                        "Content-Type": "application/json",
                        "X-AnimoraX-Event": row.event_key,
                        "X-AnimoraX-Timestamp": timestamp,
                        "X-AnimoraX-Signature": signature,
                    },
                )
                response = client.getresponse()
                response_code = response.status
                if not 200 <= response_code < 300:
                    raise ValueError("upstream_rejected")
            finally:
                client.close()
            ERPWebhookDelivery.objects.filter(pk=row.pk).update(
                status="sent", response_code=response_code, safe_error=""
            )
            ERPConnection.objects.filter(pk=connection.pk).update(
                last_dispatched_at=timezone.now()
            )
            sent += 1
        except Exception:
            ERPWebhookDelivery.objects.filter(pk=row.pk).update(
                status="failed",
                safe_error="delivery_failed",
                next_attempt_at=timezone.now() + timedelta(minutes=2**row.attempts),
            )
    return sent


from drf_spectacular.extensions import OpenApiAuthenticationExtension  # noqa: E402


class ERPAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "apps.marketplace.erp.ERPAuthentication"
    name = "erpToken"

    def get_security_definition(self, auto_schema):
        return {"type": "http", "scheme": "bearer", "bearerFormat": "ERP scoped token"}
