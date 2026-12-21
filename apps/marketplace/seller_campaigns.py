"""Seller-owned campaigns; shared delivery requires explicit admin approval."""

from django.db import transaction
from django.db.models import Q
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from apps.accounts.models import User
from apps.accounts.permissions import IsSeller, IsUnrestrictedAdmin
from apps.orders.models import SellerOrder

from .api import EnvelopeMixin
from .models import Broadcast


def seller_customers(seller, filters=None):
    filters = filters or {}
    orders = SellerOrder.objects.filter(seller_id=seller).exclude(
        status__in=("cancelled", "refunded", "payment_pending", "payment_failed")
    )
    if filters.get("category_slugs"):
        orders = orders.filter(
            items__product__category__slug__in=filters["category_slugs"]
        )
    if filters.get("cities"):
        cities = Q()
        for city in filters["cities"]:
            cities |= Q(order__address_snapshot__city__iexact=city)
        orders = orders.filter(cities)
    return User.objects.filter(
        pk__in=orders.values("order__user_id"),
        is_active=True,
        deleted_at__isnull=True,
        groups__name="customer",
    ).distinct()


class SellerCampaignSerializer(serializers.ModelSerializer):
    delivery_counts = serializers.SerializerMethodField()

    def get_delivery_counts(self, obj):
        from .campaign_delivery import delivery_counts

        return delivery_counts(obj)

    class Meta:
        model = Broadcast
        fields = (
            "id",
            "seller",
            "subject",
            "body",
            "channel",
            "scheduled_at",
            "is_active",
            "approved",
            "seller_filters",
            "recipient_ids",
            "started_at",
            "completed_at",
            "queue_completed_at",
            "rejection_reason",
            "delivery_counts",
        )
        read_only_fields = (
            "queue_completed_at",
            "rejection_reason",
            "seller",
            "approved",
            "is_active",
            "started_at",
            "completed_at",
        )

    def validate_channel(self, value):
        if value not in ("in_app", "push", "email", "sms", "whatsapp"):
            raise ValidationError("Select a supported delivery channel.")
        return value

    def validate_seller_filters(self, value):
        if not isinstance(value, dict) or set(value) - {"category_slugs", "cities"}:
            raise ValidationError("Use purchase category and order city filters.")
        for values in value.values():
            if (
                not isinstance(values, list)
                or len(values) > 100
                or any(
                    not isinstance(v, str) or not v.strip() or len(v) > 100
                    for v in values
                )
            ):
                raise ValidationError("Supply up to 100 nonempty filter values.")
        return value

    def validate_recipient_ids(self, value):
        from .serializers import BroadcastSerializer

        values = BroadcastSerializer().validate_recipient_ids(value)
        allowed = {
            str(pk)
            for pk in seller_customers(self.context["request"].user.pk)
            .filter(pk__in=values)
            .values_list("pk", flat=True)
        }
        if any(str(pk) not in allowed for pk in values):
            raise ValidationError(
                "Select only customers who purchased from your store."
            )
        return values

    def validate(self, attrs):
        from .campaign_delivery import validate_channel_content

        validate_channel_content(
            attrs.get("channel", getattr(self.instance, "channel", "in_app")),
            attrs.get("subject", getattr(self.instance, "subject", "")),
            attrs.get("body", getattr(self.instance, "body", "")),
        )
        if self.instance and (self.instance.started_at or self.instance.approved):
            raise ValidationError(
                "Approved or started campaigns cannot be edited. "
                "Pause and create a new request."
            )
        return attrs


class SellerCampaignViewSet(EnvelopeMixin, ModelViewSet):
    permission_classes = (IsSeller,)
    serializer_class = SellerCampaignSerializer
    http_method_names = ("get", "post", "patch", "head", "options")

    def get_queryset(self):
        return Broadcast.objects.filter(seller=self.request.user).order_by(
            "-created_at"
        )

    def perform_create(self, serializer):
        serializer.save(
            seller=self.request.user,
            approved=False,
            is_active=False,
            audience="customers",
            preference_category="recommendations",
        )

    def perform_update(self, serializer):
        serializer.save(approved=False, is_active=False, rejection_reason="")

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        # Serialize pending edits against administrator approval.
        self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None, **kwargs):
        row = self.get_object()
        row.is_active = False
        row.save(update_fields=["is_active"])
        return Response(self.get_serializer(row).data)

    @action(detail=False, methods=["get"])
    def customers(self, request, **kwargs):
        users = seller_customers(request.user.pk)
        q = request.query_params.get("q", "").strip()[:100]
        if q:
            users = users.filter(
                Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(email__icontains=q)
            )
        return Response(
            {
                "count": users.count(),
                "results": [
                    {"id": str(u.pk), "name": u.get_full_name() or "Customer"}
                    for u in users.order_by("pk")[:30]
                ],
            }
        )


class SellerCampaignReviewViewSet(EnvelopeMixin, ModelViewSet):
    permission_classes = (IsUnrestrictedAdmin,)
    serializer_class = SellerCampaignSerializer
    http_method_names = ("get", "post", "head", "options")
    queryset = Broadcast.objects.filter(seller__isnull=False).order_by("-created_at")

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def approve(self, request, pk=None, **kwargs):
        row = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        if row.started_at:
            raise ValidationError("Started campaigns cannot be approved again.")
        if not row.seller.is_active or row.seller.deleted_at:
            raise ValidationError("The seller account is inactive.")
        row.approved, row.is_active, row.rejection_reason = True, True, ""
        row.save(update_fields=["approved", "is_active", "rejection_reason"])
        return Response(self.get_serializer(row).data)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def resume(self, request, pk=None, **kwargs):
        row = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        if (
            not row.approved
            or row.completed_at
            or not row.seller.is_active
            or row.seller.deleted_at
        ):
            raise ValidationError(
                "Only approved, unfinished campaigns from active sellers can resume."
            )
        row.is_active = True
        row.save(update_fields=["is_active"])
        return Response(self.get_serializer(row).data)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def reject(self, request, pk=None, **kwargs):
        row = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        reason = request.data.get("reason", "")
        if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 1000:
            raise ValidationError(
                "Enter a rejection reason between 3 and 1000 characters."
            )
        if row.started_at:
            raise ValidationError("Pause started campaigns instead of rejecting them.")
        row.rejection_reason, row.approved, row.is_active = reason.strip(), False, False
        row.save(update_fields=["rejection_reason", "approved", "is_active"])
        return Response(self.get_serializer(row).data)

    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None, **kwargs):
        from .campaign_delivery import retry_campaign

        return Response({"queued": retry_campaign(self.get_object())})

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None, **kwargs):
        row = self.get_object()
        row.is_active = False
        row.save(update_fields=["is_active"])
        return Response(self.get_serializer(row).data)
