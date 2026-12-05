from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.common import api_serializers as serializers

from .models import User
from .permissions import IsCustomer


class DeleteAccountInput(serializers.Serializer):
    confirmation = serializers.ChoiceField(choices=("DELETE",))
    password = serializers.CharField(
        required=False, allow_blank=True, trim_whitespace=False, max_length=128
    )


class AccountDeletionView(GenericAPIView):
    permission_classes = (IsCustomer,)
    serializer_class = DeleteAccountInput

    @transaction.atomic
    def post(self, request):
        from rest_framework_simplejwt.token_blacklist.models import (
            BlacklistedToken,
            OutstandingToken,
        )

        from apps.carts.models import Cart, CartItem
        from apps.checkout.models import Address
        from apps.marketplace.models import (
            NewsletterSubscriber,
            OrderEditCollection,
            PushDevice,
            SocialIdentity,
            Wallet,
            WalletTopUp,
        )
        from apps.marketplace.policies import require_feature
        from apps.orders.models import Order
        from apps.payments.models import Refund
        from apps.returns.models import ReturnRequest

        require_feature("customer_account_deletion_enabled")
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = User.objects.select_for_update().get(pk=request.user.pk)
        if (
            user.is_staff
            or user.is_superuser
            or user.groups.exclude(name="customer").exists()
        ):
            raise PermissionDenied(
                "Seller/staff accounts require administrator closure."
            )
        if user.has_usable_password() and not user.check_password(
            form.validated_data.get("password", "")
        ):
            raise ValidationError({"password": "Confirm your current password."})
        if (
            Order.objects.filter(user=user)
            .exclude(
                status__in=("delivered", "cancelled", "refunded", "partially_refunded")
            )
            .exists()
        ):
            raise ValidationError(
                "Resolve ongoing orders before deleting your account."
            )
        if (
            ReturnRequest.objects.filter(customer=user)
            .exclude(status__in=("completed", "rejected"))
            .exists()
            or Refund.objects.filter(
                payment__order__user=user, status="pending"
            ).exists()
        ):
            raise ValidationError(
                "Resolve pending returns/refunds before deleting your account."
            )
        from django.db.models import Q

        if (
            OrderEditCollection.objects.filter(change__order__user=user)
            .filter(
                Q(status="refund_pending")
                | Q(
                    status="pending",
                    change__status__in=(
                        "awaiting_payment",
                        "manual_review",
                        "completed",
                    ),
                )
            )
            .exists()
        ):
            raise ValidationError(
                "Resolve edited-order payment collections before deleting your account."
            )
        if Wallet.objects.filter(user=user, balance__gt=0).exists():
            raise ValidationError(
                "Resolve the remaining wallet balance before deleting your account."
            )
        if (
            WalletTopUp.objects.filter(user=user)
            .exclude(status__in=("paid", "captured", "failed", "cancelled", "expired"))
            .exists()
        ):
            raise ValidationError(
                "Resolve pending wallet funding before deleting your account."
            )
        now, old_email = timezone.now(), user.email
        # Preserve financial references and invoices; remove login identity.
        user.email = f"deleted-{user.pk.hex}@deleted.invalid"
        user.mobile_number = None
        user.first_name = user.last_name = ""
        user.is_active, user.deleted_at = False, now
        user.set_unusable_password()
        user.save(
            update_fields=(
                "email",
                "mobile_number",
                "first_name",
                "last_name",
                "is_active",
                "deleted_at",
                "password",
            )
        )
        user.groups.clear()
        tokens = OutstandingToken.objects.filter(user=user, expires_at__gt=now)
        BlacklistedToken.objects.bulk_create(
            [BlacklistedToken(token=token) for token in tokens],
            ignore_conflicts=True,
            batch_size=500,
        )
        CartItem.objects.filter(cart__user=user, cart__status="active").delete()
        Cart.objects.filter(user=user, status="active").update(
            status="abandoned", coupon=None
        )
        Address.objects.filter(user=user).update(
            recipient_name="Deleted customer",
            mobile_number="",
            address_line_1="Deleted",
            address_line_2="",
            landmark="",
            city="",
            state="",
            postal_code="",
            latitude=None,
            longitude=None,
        )
        NewsletterSubscriber.objects.filter(email=old_email).update(
            status="unsubscribed", unsubscribed_at=now
        )
        PushDevice.objects.filter(user=user).delete()
        SocialIdentity.objects.filter(user=user).delete()
        import logging

        logging.getLogger("security.accounts").info(
            "Customer account deleted user=%s", user.pk
        )
        return Response(
            {
                "status": "success",
                "data": {
                    ("message"): (
                        "Account deleted. Financial records and issued invoices are"
                        " retained."
                    )
                },
            }
        )
