from django.db import transaction
from django.utils import timezone
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.common import api_serializers as serializers

from .models import User
from .permissions import IsCustomer, IsSuperAdmin


class DeleteAccountInput(serializers.Serializer):
    confirmation = serializers.ChoiceField(choices=("DELETE",))
    reason = serializers.CharField(max_length=1000, trim_whitespace=True)


class AdminCustomerArchiveView(GenericAPIView):
    permission_classes = (IsSuperAdmin,)
    serializer_class = DeleteAccountInput

    @transaction.atomic
    def post(self, request):
        from rest_framework_simplejwt.token_blacklist.models import (
            BlacklistedToken,
            OutstandingToken,
        )

        from apps.carts.models import Cart
        from apps.marketplace.models import (
            NewsletterSubscriber,
            OrderEditCollection,
            PushDevice,
            SocialIdentity,
            Wallet,
            WalletTopUp,
        )
        from apps.orders.models import Order
        from apps.payments.models import Refund
        from apps.returns.models import ReturnRequest

        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = get_object_or_404(User.objects.select_for_update(), pk=self.kwargs["pk"])
        if (
            user.is_staff
            or user.is_superuser
            or user.groups.exclude(name="customer").exists()
        ):
            raise PermissionDenied(
                "Seller/staff accounts require administrator closure."
            )
        if user.deleted_at:
            raise ValidationError("This account is already archived.")
        if not user.groups.filter(name="customer").exists():
            raise ValidationError("Only customer accounts can be archived here.")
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
        from .models import CustomerAccountArchive

        CustomerAccountArchive.objects.create(
            user=user,
            actor=request.user,
            reason=form.validated_data["reason"],
            profile={
                key: str(getattr(user, key) or "")
                for key in (
                    "email",
                    "mobile_number",
                    "first_name",
                    "last_name",
                    "billing_company_name",
                    "billing_tax_country",
                    "billing_tax_type",
                    "billing_tax_number",
                )
            },
        )
        now, old_email = timezone.now(), user.email
        # Preserve financial references and invoices; remove login identity.
        user.email = f"deleted-{user.pk.hex}@deleted.invalid"
        user.mobile_number = None
        user.is_active, user.deleted_at = False, now
        user.set_unusable_password()
        user.save(
            update_fields=(
                "email",
                "mobile_number",
                "first_name",
                "last_name",
                "billing_company_name",
                "billing_tax_number",
                "billing_tax_type",
                "billing_tax_country",
                "is_active",
                "deleted_at",
                "password",
            )
        )
        tokens = OutstandingToken.objects.filter(user=user, expires_at__gt=now)
        BlacklistedToken.objects.bulk_create(
            [BlacklistedToken(token=token) for token in tokens],
            ignore_conflicts=True,
            batch_size=500,
        )
        Cart.objects.filter(user=user, status="active").update(
            status="abandoned", coupon=None
        )
        NewsletterSubscriber.objects.filter(email=old_email).update(
            status="unsubscribed", unsubscribed_at=now
        )
        PushDevice.objects.filter(user=user).update(is_active=False)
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


class AccountDeletionView(GenericAPIView):
    permission_classes = (IsCustomer,)

    def post(self, request):
        raise PermissionDenied(
            "Account deletion requires an email request to store support. An administrator must review and close the account."
        )
