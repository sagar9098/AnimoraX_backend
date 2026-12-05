from django.db import transaction
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.carts.services.cart import CartError, validate_variant
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common import api_serializers as serializers

from .api import EnvelopeMixin
from .models import PosHeldCart
from .policies import require_feature
from .serializers import PosCreateSerializer


class HeldInput(PosCreateSerializer):
    label = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )


class HeldSerializer(serializers.ModelSerializer):
    class Meta:
        model = PosHeldCart
        fields = "__all__"
        read_only_fields = tuple(field.name for field in PosHeldCart._meta.fields)


class PosHeldCartViewSet(
    EnvelopeMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, GenericViewSet
):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = HeldSerializer
    pagination_class = CataloguePageNumberPagination

    def get_queryset(self):
        require_feature("pos_enabled")
        return PosHeldCart.objects.filter(
            operator=self.request.user, status="held"
        ).order_by("-created_at", "pk")

    @transaction.atomic
    def create(self, request, **kwargs):
        require_feature("pos_enabled")
        require_feature("pos_holds_enabled")
        form = HeldInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        warehouse = data["warehouse"]
        if (
            not IsAdmin().has_permission(request, self)
            and warehouse.seller_id != request.user.pk
        ):
            raise PermissionDenied("Hold stock from your own warehouse.")
        payload = []
        for item in data["items"]:
            if item["variant"].product.seller_id != warehouse.seller_id:
                raise ValidationError(
                    "All held products must belong to the selected store."
                )
            try:
                quantity = validate_variant(
                    item["variant"], item["quantity"], check_stock=False
                )
            except CartError as error:
                raise ValidationError(str(error)) from error
            payload.append(
                {"variant": str(item["variant"].pk), "quantity": str(quantity)}
            )
        defaults = {
            "operator": request.user,
            "warehouse": warehouse,
            "customer": data.get("customer"),
            "label": data["label"],
            "items": payload,
        }
        row, created = PosHeldCart.objects.get_or_create(
            idempotency_key=data["idempotency_key"], defaults=defaults
        )
        if not created and (
            row.operator_id != request.user.pk
            or row.warehouse_id != warehouse.pk
            or row.customer_id != getattr(data.get("customer"), "pk", None)
            or row.items != payload
        ):
            raise ValidationError("This hold key was already used for another cart.")
        return Response(self.get_serializer(row).data, status=201 if created else 200)

    @action(detail=True, methods=("post",))
    def resume(self, request, pk=None, **kwargs):
        require_feature("pos_holds_enabled")
        serializers.Serializer(data=request.data).is_valid(raise_exception=True)
        return Response(self.get_serializer(self.get_object()).data)

    @transaction.atomic
    def destroy(self, request, pk=None, **kwargs):
        row = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        row.status = "discarded"
        row.save(update_fields=("status", "updated_at"))
        return Response(status=204)
