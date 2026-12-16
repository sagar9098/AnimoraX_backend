from apps.orders.client_context import request_client

"""Checkout scoped by a hashed guest-cart secret; never grants an account login."""

import uuid
from datetime import timedelta

from django.contrib.auth.models import Group
from django.core import signing
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.carts.models import Cart
from apps.carts.services.cart import hash_guest_token
from apps.checkout.models import Address
from apps.checkout.serializers import AddressSerializer, CheckoutQuoteSerializer
from apps.checkout.services.quote import CheckoutError, create_checkout_quote
from apps.common import api_serializers as serializers
from apps.orders.models import Order
from apps.orders.serializers import OrderSerializer
from apps.orders.services.cancellation import (
    OrderCancellationError,
    cancel_customer_order,
)
from apps.orders.services.creation import OrderCreationError, create_order_from_quote
from apps.payments.models import Payment
from apps.payments.serializers import PaymentSerializer, PaymentVerifySerializer
from apps.payments.services.processor import (
    PaymentError,
    create_payment,
    retry_payment,
    verify_payment,
)

from .api import EnvelopeMixin
from .models import GuestCheckoutSession
from .policies import business_settings


class GuestCheckoutThrottle(SimpleRateThrottle):
    scope = "guest_checkout"
    rate = "60/hour"

    def get_cache_key(self, request, view):
        return f"guest-checkout:{self.get_ident(request)}"


class GuestQuoteSerializer(serializers.Serializer):
    currency = serializers.RegexField(r"^[A-Z]{3}$", required=False)
    email = serializers.EmailField(max_length=254)
    address = AddressSerializer()
    billing_address = AddressSerializer(required=False, allow_null=True)
    payment_method = serializers.ChoiceField(choices=("cod", "online"))
    shipping_choices = serializers.DictField(
        child=serializers.CharField(max_length=64), required=False, default=dict
    )


class GuestOrderSerializer(serializers.Serializer):
    checkout_quote = serializers.UUIDField()
    idempotency_key = serializers.CharField(max_length=100)


class GuestPaymentSerializer(serializers.Serializer):
    order = serializers.UUIDField()
    idempotency_key = serializers.CharField(max_length=100)
    provider = serializers.SlugField(max_length=64, required=False)


def guest_session(request):
    token = request.headers.get("X-Cart-Token", "")
    if not 32 <= len(token) <= 2000:
        raise PermissionDenied("A valid guest checkout session is required.")
    if ":" in token:
        try:
            payload = signing.loads(
                token, salt="guest-order-access", max_age=30 * 86400
            )
            return get_object_or_404(
                GuestCheckoutSession.objects.select_related("user", "cart"),
                pk=payload["session"],
                expires_at__gt=timezone.now(),
            )
        except (signing.BadSignature, KeyError, ValueError) as error:
            raise PermissionDenied(
                "This guest access link is invalid or expired."
            ) from error
    return get_object_or_404(
        GuestCheckoutSession.objects.select_related("user", "cart"),
        token_hash=hash_guest_token(token),
        expires_at__gt=timezone.now(),
    )


def guest_access_token(session):
    return signing.dumps({"session": str(session.pk)}, salt="guest-order-access")


class GuestCheckoutView(EnvelopeMixin, APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (GuestCheckoutThrottle,)
    serializer_class = GuestQuoteSerializer
    operation = "quote"

    def post(self, request, order_id=None):
        if self.operation == "access":

            class AccessSerializer(serializers.Serializer):
                token = serializers.CharField(max_length=2000)

            serializer = AccessSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            try:
                payload = signing.loads(
                    serializer.validated_data["token"],
                    salt="guest-order-access",
                    max_age=30 * 86400,
                )
                get_object_or_404(
                    GuestCheckoutSession,
                    pk=payload["session"],
                    expires_at__gt=timezone.now(),
                )
            except (signing.BadSignature, KeyError, ValueError) as error:
                raise PermissionDenied(
                    "This guest access link is invalid or expired."
                ) from error
            return Response(
                {"guest_checkout_token": serializer.validated_data["token"]}
            )
        if self.operation == "quote":
            return self.quote(request)
        session = guest_session(request)
        if self.operation == "order":
            serializer = GuestOrderSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            try:
                order, created = create_order_from_quote(
                    client_context=request_client(request),
                    user=session.user,
                    quote_id=serializer.validated_data["checkout_quote"],
                    idempotency_key=serializer.validated_data["idempotency_key"],
                    guest_session_id=session.pk,
                )
            except OrderCreationError as error:
                raise ValidationError(str(error)) from error
            order.guest_email = session.email
            order.save(update_fields=("guest_email",))
            return Response(OrderSerializer(order).data, status=201 if created else 200)
        if self.operation == "cancel":

            class CancelSerializer(serializers.Serializer):
                reason = serializers.CharField(max_length=500, min_length=3)

            serializer = CancelSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            try:
                order, _ = cancel_customer_order(
                    user=session.user,
                    order_id=order_id,
                    reason=serializer.validated_data["reason"],
                )
            except OrderCancellationError as error:
                raise ValidationError(str(error)) from error
            return Response(OrderSerializer(order).data)
        if self.operation == "payment":
            serializer = GuestPaymentSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data
            get_object_or_404(Order, pk=data["order"], user=session.user)
            try:
                payment, created = create_payment(
                    user=session.user,
                    order_id=data["order"],
                    idempotency_key=data["idempotency_key"],
                    provider_code=data.get("provider"),
                )
            except PaymentError as error:
                raise ValidationError(str(error)) from error
            return Response(
                PaymentSerializer(payment).data, status=201 if created else 200
            )
        if self.operation == "verify":
            payment = get_object_or_404(
                Payment, order_id=order_id, order__user=session.user
            )
            serializer = PaymentVerifySerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            try:
                payment, _ = verify_payment(
                    user=session.user,
                    payment_id=payment.pk,
                    **serializer.validated_data,
                )
            except PaymentError as error:
                raise ValidationError(str(error)) from error
            return Response(PaymentSerializer(payment).data)
        if self.operation == "retry":

            class RetrySerializer(serializers.Serializer):
                idempotency_key = serializers.CharField(max_length=100)

            serializer = RetrySerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            payment = get_object_or_404(
                Payment, order_id=order_id, order__user=session.user
            )
            try:
                payment, _ = retry_payment(
                    user=session.user,
                    payment_id=payment.pk,
                    **serializer.validated_data,
                )
            except PaymentError as error:
                raise ValidationError(str(error)) from error
            return Response(PaymentSerializer(payment).data)
        raise ValidationError("Unsupported guest operation.")

    @transaction.atomic
    def quote(self, request):
        if not business_settings().guest_checkout_enabled:
            raise ValidationError(
                "Guest checkout is currently disabled. Sign in to continue."
            )
        serializer = GuestQuoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token = request.headers.get("X-Cart-Token", "")
        if not 32 <= len(token) <= 256:
            raise PermissionDenied("Create a guest cart first.")
        cart = get_object_or_404(
            Cart.objects.select_for_update(),
            guest_token_hash=hash_guest_token(token),
            status="active",
        )
        session = GuestCheckoutSession.objects.filter(cart=cart).first()
        if session and session.expires_at <= timezone.now():
            raise PermissionDenied("This guest checkout expired. Start a new cart.")
        if not session:
            if cart.user_id:
                raise PermissionDenied("This cart is already linked to an account.")
            user = User(
                email=f"guest-{uuid.uuid4().hex}@checkout.animorax.invalid",
                first_name=serializer.validated_data["address"]["recipient_name"],
                is_active=False,
            )
            user.set_unusable_password()
            user.save()
            user.groups.add(Group.objects.get(name="customer"))
            session = GuestCheckoutSession.objects.create(
                cart=cart,
                user=user,
                email=serializer.validated_data["email"].lower(),
                token_hash=hash_guest_token(token),
                expires_at=timezone.now() + timedelta(days=30),
            )
            cart.user = user
            cart.save(update_fields=("user",))
        session.email = serializer.validated_data["email"].lower()
        session.save(update_fields=("email", "updated_at"))
        data = serializer.validated_data
        shipping, _ = Address.objects.update_or_create(
            user=session.user,
            label="Guest delivery",
            defaults={
                k: v
                for k, v in data["address"].items()
                if k not in {"label", "is_default"}
            },
        )
        billing = None
        if data.get("billing_address"):
            billing, _ = Address.objects.update_or_create(
                user=session.user,
                label="Guest billing",
                defaults={
                    k: v
                    for k, v in data["billing_address"].items()
                    if k not in {"label", "is_default"}
                },
            )
        try:
            quote = create_checkout_quote(
                user=session.user,
                cart=cart,
                address=shipping,
                billing_address=billing,
                payment_method=data["payment_method"],
                shipping_choices=data["shipping_choices"],
                currency=data.get("currency"),
            )
        except CheckoutError as error:
            raise ValidationError(str(error)) from error
        return Response(
            {
                **CheckoutQuoteSerializer(quote).data,
                "guest_checkout_token": guest_access_token(session),
            },
            status=201,
        )

    def get(self, request, order_id=None):
        session = guest_session(request)
        if self.operation == "payment-detail":
            payment = get_object_or_404(
                Payment, order_id=order_id, order__user=session.user
            )
            return Response(PaymentSerializer(payment).data)
        order = get_object_or_404(
            Order.objects.prefetch_related("seller_orders__items", "status_history"),
            pk=order_id,
            user=session.user,
        )
        return Response(OrderSerializer(order).data)
