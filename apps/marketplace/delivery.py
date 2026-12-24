from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.accounts.models import User
from apps.accounts.permissions import IsAdmin, IsDeliveryPartnerOrAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers
from apps.common.db_locks import row_lock_options
from apps.shipping.models import Shipment
from apps.shipping.services.delivery_verification import verify_delivery_code
from apps.shipping.services.shipments import ShipmentError, apply_tracking_event
from apps.storefront.currency import get_store_currency

from .api import EnvelopeMixin
from .models import (
    DeliveryAssignment,
    DeliveryAssignmentEvent,
    DeliveryCashRemittance,
    DeliveryWithdrawal,
)
from .policies import business_settings, require_feature


def balances(staff, currency):
    assignments = DeliveryAssignment.objects.filter(staff=staff, currency=currency)
    earned = assignments.filter(completed_at__isnull=False).aggregate(
        total=Sum("delivery_fee")
    )["total"] or Decimal("0")
    collected = assignments.filter(cash_collected_at__isnull=False).aggregate(
        total=Sum("cash_due")
    )["total"] or Decimal("0")
    remitted = DeliveryCashRemittance.objects.filter(
        staff=staff, currency=currency
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    reserved = DeliveryWithdrawal.objects.filter(
        staff=staff, currency=currency, status__in=("pending", "approved", "paid")
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return {
        "currency": currency,
        "earned": earned,
        "withdrawable": earned - reserved,
        "cash_collected": collected,
        "cash_remitted": remitted,
        "cash_outstanding": collected - remitted,
    }


def is_admin(request, view):
    return IsAdmin().has_permission(request, view)


class AssignmentSerializer(serializers.ModelSerializer):
    tracking_number = serializers.CharField(
        source="shipment.tracking_number", read_only=True
    )
    status = serializers.CharField(source="shipment.status", read_only=True)
    staff_email = serializers.EmailField(source="staff.email", read_only=True)
    delivery_address = serializers.SerializerMethodField()
    verification_required = serializers.BooleanField(
        source="shipment.delivery_verification_required", read_only=True
    )

    def get_delivery_address(self, obj):
        snapshot = obj.shipment.seller_order.order.address_snapshot
        return {
            key: snapshot.get(key, "")
            for key in (
                "recipient_name",
                "mobile_number",
                "address_line_1",
                "address_line_2",
                "city",
                "state",
                "postal_code",
                "country_code",
            )
        }

    class Meta:
        model = DeliveryAssignment
        fields = (
            "id",
            "shipment",
            "staff",
            "staff_email",
            "tracking_number",
            "status",
            "delivery_address",
            "verification_required",
            "currency",
            "delivery_fee",
            "cash_due",
            "cash_collected_at",
            "completed_at",
            "created_at",
        )
        read_only_fields = fields


class AssignSerializer(serializers.Serializer):
    shipment = serializers.PrimaryKeyRelatedField(queryset=Shipment.objects.all())
    staff = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_active=True, groups__name="delivery_partner")
    )
    note = serializers.CharField(min_length=3, max_length=500)


class StatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=("picked_up", "in_transit", "out_for_delivery", "delivery_failed")
    )
    note = serializers.CharField(min_length=3, max_length=500)


class CompleteSerializer(serializers.Serializer):
    code = serializers.RegexField(r"^[0-9]{6}$", required=False, default="")
    cash_collected = serializers.BooleanField(default=False)


class DeliveryManagementViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = AssignmentSerializer
    queryset = DeliveryAssignment.objects.select_related(
        "staff", "shipment__seller_order__order"
    )

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset.none()
        return (
            self.queryset
            if is_admin(self.request, self)
            else self.queryset.filter(shipment__seller_order__seller=self.request.user)
        )

    @action(detail=False, methods=("get",))
    def staff(self, request, **kwargs):
        require_feature("delivery_staff_enabled")
        return Response(
            list(
                User.objects.filter(
                    is_active=True, groups__name="delivery_partner"
                ).values("id", "first_name", "last_name", "email")[:200]
            )
        )

    @action(detail=False, methods=("post",), serializer_class=AssignSerializer)
    def assign(self, request, **kwargs):
        require_feature("delivery_staff_enabled")
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        from .models import DeliveryProfile

        staff_profile = DeliveryProfile.objects.filter(staff=data["staff"]).first()
        if staff_profile and (
            not staff_profile.is_active
            or staff_profile.seller_id
            and staff_profile.seller_id != request.user.pk
            and not is_admin(request, self)
        ):
            raise ValidationError(
                "This delivery representative is unavailable for this store."
            )
        with transaction.atomic():
            shipment = (
                Shipment.objects.select_for_update(**row_lock_options())
                .select_related("seller_order__order")
                .get(pk=data["shipment"].pk)
            )
            if (
                not is_admin(request, self)
                and shipment.seller_order.seller_id != request.user.id
            ):
                raise PermissionDenied("Choose your own shipment.")
            if shipment.status in {"delivered", "cancelled", "failed", "creating"}:
                raise ValidationError(
                    "This shipment cannot be assigned in its current state."
                )
            other = (
                Shipment.objects.filter(seller_order=shipment.seller_order)
                .exclude(status__in=("cancelled", "failed"))
                .exclude(pk=shipment.pk)
            )
            from .models import OrderEditCollection

            extra_dues = OrderEditCollection.objects.filter(
                change__proposed__seller_order=str(shipment.seller_order_id),
                change__status="completed",
                method="cod",
                status="pending",
            )
            extra_cash = sum(
                (
                    -due.change.refund_amount
                    for due in extra_dues.select_related("change")
                ),
                Decimal(0),
            )
            if (
                shipment.seller_order.order.payment_method == "cod" or extra_cash
            ) and other.exists():
                raise ValidationError(
                    "Split COD shipments require an explicit collection "
                    "allocation before staff assignment."
                )
            assignment = (
                DeliveryAssignment.objects.select_for_update()
                .filter(shipment=shipment)
                .first()
            )
            if assignment and (
                assignment.completed_at
                or assignment.cash_collected_at
                or shipment.status not in {"created", "label_ready"}
            ):
                raise ValidationError(
                    "A picked-up or completed delivery cannot change representative."
                )
            if assignment:
                assignment.staff = data["staff"]
                assignment.assigned_by = request.user
                assignment.save(update_fields=("staff", "assigned_by", "updated_at"))
            else:
                assignment = DeliveryAssignment.objects.create(
                    shipment=shipment,
                    staff=data["staff"],
                    assigned_by=request.user,
                    currency=get_store_currency(),
                    delivery_fee=business_settings().delivery_fee_per_order,
                    cash_due=shipment.seller_order.grand_total
                    if shipment.seller_order.order.payment_method == "cod"
                    else extra_cash,
                )
            DeliveryAssignmentEvent.objects.create(
                assignment=assignment,
                actor=request.user,
                staff=data["staff"],
                action="assigned",
                note=data["note"],
            )
        return Response(AssignmentSerializer(assignment).data)


class StaffDeliveryViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsDeliveryPartnerOrAdmin,)
    serializer_class = AssignmentSerializer
    queryset = DeliveryAssignment.objects.select_related(
        "staff", "shipment__seller_order__order"
    )

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset.none()
        return self.queryset.filter(staff=self.request.user)

    @action(detail=True, methods=("post",), serializer_class=StatusSerializer)
    def progress(self, request, pk=None, **kwargs):
        require_feature("delivery_staff_enabled")
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        with transaction.atomic():
            assignment = self.get_object()
            shipment = Shipment.objects.select_for_update().get(
                pk=assignment.shipment_id
            )
            if not DeliveryAssignment.objects.filter(
                pk=assignment.pk, staff=request.user
            ).exists():
                raise PermissionDenied("This delivery was reassigned.")
            target = form.validated_data["status"]
            transitions = {
                "created": {"picked_up"},
                "label_ready": {"picked_up"},
                "picked_up": {"in_transit", "out_for_delivery"},
                "in_transit": {"out_for_delivery", "delivery_failed"},
                "out_for_delivery": {"delivery_failed"},
                "delivery_failed": {"out_for_delivery"},
            }
            if target != shipment.status and target not in transitions.get(
                shipment.status, set()
            ):
                raise ValidationError("This delivery status transition is not allowed.")
            if target != shipment.status:
                apply_tracking_event(
                    shipment_id=shipment.id,
                    status=target,
                    occurred_at=max(
                        timezone.now(),
                        shipment.last_tracking_event_at or timezone.now(),
                    ),
                    description=form.validated_data["note"],
                )
                DeliveryAssignmentEvent.objects.create(
                    assignment=assignment,
                    actor=request.user,
                    staff=request.user,
                    action=target,
                    note=form.validated_data["note"],
                )
        return Response(AssignmentSerializer(self.get_object()).data)

    @action(detail=True, methods=("post",), serializer_class=CompleteSerializer)
    # Deliberately not wrapped in one request-wide transaction: a wrong delivery
    # code must keep its attempt count, or the 6-digit code could be brute forced.
    # Every write below runs in its own atomic block.
    def complete(self, request, pk=None, **kwargs):
        require_feature("delivery_staff_enabled")
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        assignment = self.get_object()
        if assignment.cash_due > 0 and not form.validated_data["cash_collected"]:
            raise ValidationError(
                "Confirm the full cash-on-delivery amount was collected."
            )
        try:
            shipment = assignment.shipment
            if shipment.delivery_verification_required:
                verify_delivery_code(
                    shipment_id=shipment.id,
                    actor=request.user,
                    code=form.validated_data["code"],
                    is_delivery_staff=True,
                )
            elif shipment.status not in {"out_for_delivery", "delivered"}:
                raise ValidationError("The shipment must be out for delivery first.")
            with transaction.atomic():
                User.objects.select_for_update().get(pk=request.user.id)
                locked = DeliveryAssignment.objects.select_for_update().get(
                    pk=assignment.id, staff=request.user
                )
                shipment = Shipment.objects.select_for_update().get(
                    pk=locked.shipment_id
                )
                from .models import OrderEditCollection
                from .order_collections import collect_due

                for due in OrderEditCollection.objects.filter(
                    change__proposed__seller_order=str(shipment.seller_order_id),
                    change__status="completed",
                    method="cod",
                    status="pending",
                ):
                    if not locked.cash_due or not form.validated_data["cash_collected"]:
                        raise ValidationError(
                            "Collect the revised order's COD dues first."
                        )
                    collect_due(due.pk, request.user, f"delivery-{locked.pk}")
                if (
                    not shipment.delivery_verification_required
                    and shipment.status != "delivered"
                ):
                    apply_tracking_event(
                        shipment_id=shipment.id,
                        status="delivered",
                        occurred_at=max(
                            timezone.now(),
                            shipment.last_tracking_event_at or timezone.now(),
                        ),
                        description="Delivered by the assigned representative.",
                    )
                if not locked.completed_at:
                    locked.completed_at = timezone.now()
                    if locked.cash_due:
                        locked.cash_collected_at = timezone.now()
                    locked.save(
                        update_fields=(
                            "completed_at",
                            "cash_collected_at",
                            "updated_at",
                        )
                    )
                    DeliveryAssignmentEvent.objects.create(
                        assignment=locked,
                        actor=request.user,
                        staff=request.user,
                        action="completed",
                        note="Goods handed over; collection confirmed.",
                    )
        except ShipmentError as error:
            raise ValidationError(str(error)) from error
        return Response(AssignmentSerializer(self.get_object()).data)


class DeliveryBalanceView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsDeliveryPartnerOrAdmin,)
    serializer_class = CompleteSerializer

    def get(self, request):
        return Response(balances(request.user, get_store_currency()))


class RemittanceSerializer(serializers.ModelSerializer):
    reference = serializers.CharField(max_length=160)
    staff = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(groups__name="delivery_partner")
    )

    class Meta:
        model = DeliveryCashRemittance
        fields = "__all__"
        read_only_fields = ("actor", "currency", "created_at", "updated_at")


class CashRemittanceViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = RemittanceSerializer
    queryset = DeliveryCashRemittance.objects.all()

    def create(self, request, **kwargs):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        with transaction.atomic():
            User.objects.select_for_update().get(pk=data["staff"].pk)
            previous = DeliveryCashRemittance.objects.filter(
                reference=data["reference"]
            ).first()
            if previous:
                if (
                    previous.staff_id != data["staff"].id
                    or previous.amount != data["amount"]
                ):
                    raise ValidationError("This receipt reference was already used.")
                return Response(self.get_serializer(previous).data)
            currency = get_store_currency()
            if data["amount"] > balances(data["staff"], currency)["cash_outstanding"]:
                raise ValidationError(
                    "The remittance exceeds the representative's outstanding cash."
                )
            remittance = form.save(actor=request.user, currency=currency)
        return Response(self.get_serializer(remittance).data, status=201)


class DeliveryWithdrawalSerializer(serializers.ModelSerializer):
    idempotency_key = serializers.CharField(max_length=80)

    class Meta:
        model = DeliveryWithdrawal
        fields = "__all__"
        read_only_fields = (
            "staff",
            "currency",
            "status",
            "reviewed_by",
            "note",
            "payment_reference",
            "created_at",
            "updated_at",
        )


class DeliveryWithdrawalViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsDeliveryPartnerOrAdmin,)
    serializer_class = DeliveryWithdrawalSerializer
    queryset = DeliveryWithdrawal.objects.all()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset.none()
        return (
            self.queryset
            if is_admin(self.request, self)
            and self.request.path.startswith("/api/v1/admin/")
            else self.queryset.filter(staff=self.request.user)
        )

    def create(self, request, **kwargs):
        require_feature("delivery_staff_enabled")
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        with transaction.atomic():
            User.objects.select_for_update().get(pk=request.user.pk)
            previous = DeliveryWithdrawal.objects.filter(
                idempotency_key=data["idempotency_key"]
            ).first()
            if previous:
                if (
                    previous.staff_id != request.user.id
                    or previous.amount != data["amount"]
                ):
                    raise ValidationError("This request key was already used.")
                return Response(self.get_serializer(previous).data)
            currency = get_store_currency()
            if (
                data["amount"] < business_settings().delivery_minimum_withdrawal
                or data["amount"] > balances(request.user, currency)["withdrawable"]
            ):
                raise ValidationError(
                    "Meet the withdrawal minimum without exceeding available earnings."
                )
            withdrawal = form.save(staff=request.user, currency=currency)
        return Response(self.get_serializer(withdrawal).data, status=201)

    @action(detail=True, methods=("post",), permission_classes=(IsAdmin,))
    def review(self, request, pk=None, **kwargs):
        from .api import WithdrawalReviewSerializer

        form = WithdrawalReviewSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        with transaction.atomic():
            withdrawal = DeliveryWithdrawal.objects.select_for_update().get(
                pk=self.get_object().id
            )
            data = form.validated_data
            allowed = {
                "pending": {"approved", "rejected"},
                "approved": {"paid", "rejected"},
            }
            if data["status"] != withdrawal.status and data[
                "status"
            ] not in allowed.get(withdrawal.status, set()):
                raise ValidationError("This payout transition is not allowed.")
            if data["status"] == "paid" and not data["payment_reference"]:
                raise ValidationError("Record the completed transfer reference.")
            if data["status"] != withdrawal.status:
                withdrawal.status = data["status"]
                withdrawal.note = data["note"]
                withdrawal.payment_reference = data["payment_reference"]
                withdrawal.reviewed_by = request.user
                withdrawal.save()
        return Response(self.get_serializer(withdrawal).data)
