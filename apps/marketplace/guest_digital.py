import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core import signing
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.common import api_serializers as serializers
from apps.common.views import download_media_asset
from apps.orders.models import OrderItem

from .api import EnvelopeMixin
from .digital import paid_entitlement
from .guest_checkout import guest_session
from .models import (
    DigitalAsset,
    DigitalDownload,
    DigitalOrderFile,
    GuestDigitalVerification,
)
from .policies import require_feature


class EmptySerializer(serializers.Serializer):
    pass


class GuestCodeSerializer(serializers.Serializer):
    code = serializers.RegexField(r"^\d{6}$")


class DownloadGrantSerializer(serializers.Serializer):
    grant = serializers.CharField(max_length=2000)


class GuestDigitalThrottle(SimpleRateThrottle):
    scope = "guest_digital"
    rate = "30/hour"

    def allow_request(self, request, view):
        self.rate = "6/hour" if view.operation == "request-code" else "30/hour"
        self.num_requests, self.duration = self.parse_rate(self.rate)
        return super().allow_request(request, view)

    def get_cache_key(self, request, view):
        session = guest_session(request)
        return f"guest-digital:{session.pk}:{view.operation}"


def purchased_item(session, item_id, lock=False):
    queryset = OrderItem.objects.select_related("seller_order__order", "variant")
    if lock:
        queryset = queryset.select_for_update()
    item = get_object_or_404(
        queryset,
        pk=item_id,
        seller_order__order__user=session.user,
        seller_order__order__guest_email__gt="",
    )
    if not paid_entitlement(item):
        raise PermissionDenied("A captured, unrefunded payment is required.")
    asset = get_object_or_404(
        DigitalAsset.objects.select_related("asset"),
        variant_id=item.variant_id,
        is_active=True,
    )
    if (
        item.seller_order.order.placed_at + timedelta(days=asset.access_days)
        <= timezone.now()
    ):
        raise PermissionDenied("The download access period has expired.")
    return item, asset


class GuestDigitalView(EnvelopeMixin, APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (GuestDigitalThrottle,)
    serializer_class = EmptySerializer
    operation = "request-code"

    def post(self, request, item_id):
        require_feature("digital_products_enabled")
        session = guest_session(request)
        if self.operation == "request-code":
            serializer = EmptySerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            # Console/file email backends would put the OTP into logs or files.
            if settings.EMAIL_BACKEND.endswith(
                ("console.EmailBackend", "filebased.EmailBackend", "dummy.EmailBackend")
            ):
                raise ValidationError(
                    "Configure an email delivery service to verify guest downloads."
                )
            with transaction.atomic():
                item, _ = purchased_item(session, item_id, lock=True)
                now = timezone.now()
                verification = (
                    GuestDigitalVerification.objects.select_for_update()
                    .filter(order_item=item, session=session)
                    .first()
                )
                if verification and verification.sent_at > now - timedelta(seconds=60):
                    raise ValidationError(
                        "Wait one minute before requesting another code."
                    )
                if (
                    verification
                    and verification.blocked_until
                    and verification.blocked_until > now
                ):
                    raise ValidationError("Too many failed attempts. Try again later.")
                code = f"{secrets.randbelow(1000000):06d}"
                verification, _ = GuestDigitalVerification.objects.update_or_create(
                    order_item=item,
                    session=session,
                    defaults={
                        "code_hash": make_password(code),
                        "expires_at": now + timedelta(minutes=10),
                        "sent_at": now,
                        "attempts": 0,
                        "verified_at": None,
                    },
                )
            try:
                send_mail(
                    "Verify your digital download",
                    f"Your download verification code is {code}. "
                    "It expires in 10 minutes.",
                    settings.DEFAULT_FROM_EMAIL,
                    [item.seller_order.order.guest_email],
                    fail_silently=False,
                )
            except Exception as error:
                GuestDigitalVerification.objects.filter(pk=verification.pk).update(
                    expires_at=timezone.now()
                )
                raise ValidationError(
                    "The verification email could not be sent. Please retry later."
                ) from error
            return Response(
                {"message": "A code was sent to the order email address."}, status=202
            )
        if self.operation == "verify":
            serializer = GuestCodeSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            invalid = False
            with transaction.atomic():
                item, _ = purchased_item(session, item_id, lock=True)
                verification = (
                    GuestDigitalVerification.objects.select_for_update()
                    .filter(order_item=item, session=session)
                    .first()
                )
                now = timezone.now()
                if (
                    not verification
                    or verification.expires_at <= now
                    or verification.attempts >= 5
                    or verification.verified_at
                ):
                    invalid = True
                elif not check_password(
                    serializer.validated_data["code"], verification.code_hash
                ):
                    verification.attempts += 1
                    if verification.attempts >= 5:
                        verification.blocked_until = now + timedelta(minutes=30)
                    verification.save(
                        update_fields=("attempts", "blocked_until", "updated_at")
                    )
                    invalid = True
                else:
                    verification.verified_at = now
                    verification.save(update_fields=("verified_at", "updated_at"))
            if invalid:
                raise ValidationError("The verification code is invalid or expired.")
            grant = signing.dumps(
                {
                    "item": str(item.pk),
                    "session": str(session.pk),
                    "verification": str(verification.pk),
                    "verified_at": verification.verified_at.isoformat(),
                },
                salt="guest-digital-download",
            )
            return Response({"grant": grant})
        serializer = DownloadGrantSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            grant = signing.loads(
                serializer.validated_data["grant"],
                salt="guest-digital-download",
                max_age=600,
            )
            if grant["item"] != str(item_id) or grant["session"] != str(session.pk):
                raise ValueError
        except (signing.BadSignature, KeyError, ValueError) as error:
            raise PermissionDenied(
                "Verify your order email before downloading."
            ) from error
        with transaction.atomic():
            item, asset = purchased_item(session, item_id, lock=True)
            verification = GuestDigitalVerification.objects.filter(
                pk=grant["verification"], session=session, order_item=item
            ).first()
            if (
                not verification
                or not verification.verified_at
                or verification.verified_at.isoformat() != grant["verified_at"]
            ):
                raise PermissionDenied("Verify your order email before downloading.")
            if (
                DigitalDownload.objects.filter(
                    order_item=item, digital_asset=asset
                ).count()
                >= asset.download_limit
            ):
                raise PermissionDenied("The download limit has been reached.")
            assigned = (
                DigitalOrderFile.objects.filter(order_item=item)
                .select_related("asset")
                .first()
            )
            file = assigned.asset if assigned else asset.asset
            if file.status != "clean":
                raise PermissionDenied("The file is not currently available.")
            response = download_media_asset(file)
            DigitalDownload.objects.create(
                order_item=item, digital_asset=asset, customer=session.user
            )
            response["Cache-Control"] = "private, no-store"
            return response
