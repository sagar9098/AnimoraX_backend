from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.common.db_locks import row_lock_options
from apps.accounts.permissions import IsCustomer, IsSeller
from apps.common.media import claim_media_assets
from apps.common.models import MediaAsset
from apps.common.views import download_media_asset
from apps.orders.models import OrderItem
from apps.payments.models import Payment
from apps.payments.services.processor import settled_amount

from .api import AdminResource, EnvelopeMixin
from .models import DigitalAsset, DigitalDownload
from .policies import require_feature
from .serializers import DigitalAssetSerializer


class DigitalAssetViewSet(AdminResource):
    permission_classes = (IsSeller,)
    serializer_class = DigitalAssetSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return DigitalAsset.objects.none()
        return DigitalAsset.objects.filter(
            variant__product__seller=self.request.user
        ).select_related("variant__product", "asset")

    def _save_asset(self, serializer):
        require_feature("digital_products_enabled")
        variant = serializer.validated_data.get(
            "variant", getattr(serializer.instance, "variant", None)
        )
        asset = serializer.validated_data.get(
            "asset", getattr(serializer.instance, "asset", None)
        )
        if (
            variant.product.seller_id != self.request.user.id
            or asset.owner_id != self.request.user.id
        ):
            raise PermissionDenied("Choose your own product and uploaded file.")
        if variant.requires_shipping:
            raise ValidationError(
                "Disable physical shipping on the digital variant first."
            )
        if (
            asset.status != "clean"
            or asset.purpose != MediaAsset.Purpose.DIGITAL_PRODUCT
        ):
            raise ValidationError(
                "Upload a digital product file and finish scanning first."
            )
        with transaction.atomic():
            if not serializer.instance or serializer.instance.asset_id != asset.id:
                claim_media_assets(
                    owner=self.request.user,
                    asset_ids=[asset.id],
                    purpose=MediaAsset.Purpose.DIGITAL_PRODUCT,
                    claim_type="digital_product",
                    claim_id=variant.id,
                )
            serializer.save()

    def perform_create(self, serializer):
        self._save_asset(serializer)

    def perform_update(self, serializer):
        self._save_asset(serializer)


def paid_entitlement(item):
    if item.is_removed:
        return False
    payment = Payment.objects.filter(order=item.seller_order.order).first()
    if not payment or (
        payment.status != "captured"
        and not (
            payment.status == "partially_refunded"
            and settled_amount(payment) == item.seller_order.order.grand_total
        )
    ):
        return False
    if item.seller_order.status in {"cancelled", "refunded", "partially_refunded"}:
        return False
    return True


class CustomerDownloadViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsCustomer,)
    serializer_class = DigitalAssetSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return DigitalAsset.objects.none()
        return DigitalAsset.objects.filter(
            is_active=True,
            variant__order_items__seller_order__order__user=self.request.user,
        ).distinct()

    def list(self, request, **kwargs):
        require_feature("digital_products_enabled")
        items = OrderItem.objects.filter(
            seller_order__order__user=request.user,
            variant__digitalasset__is_active=True,
        ).select_related("seller_order__order", "variant__digitalasset")
        data = []
        for item in items:
            asset = item.variant.digitalasset
            if paid_entitlement(item):
                data.append(
                    {
                        "id": str(item.id),
                        "title": asset.title,
                        "order": item.seller_order.order.order_number,
                        "remaining": max(
                            0,
                            asset.download_limit
                            - DigitalDownload.objects.filter(
                                order_item=item, digital_asset=asset
                            ).count(),
                        ),
                        "expires_at": item.seller_order.order.placed_at
                        + timedelta(days=asset.access_days),
                        "available": item.seller_order.order.placed_at
                        + timedelta(days=asset.access_days)
                        > timezone.now(),
                    }
                )
        return Response(data)

    def retrieve(self, request, *args, **kwargs):
        raise PermissionDenied("Use the purchased download action.")

    @action(detail=True, methods=("get", "post"))
    def download(self, request, pk=None, **kwargs):
        require_feature("digital_products_enabled")
        with transaction.atomic():
            item = get_object_or_404(
                OrderItem.objects.select_for_update(**row_lock_options()).select_related(
                    "seller_order__order", "variant__digitalasset__asset"
                ),
                pk=pk,
                seller_order__order__user=request.user,
            )
            asset = get_object_or_404(
                DigitalAsset, variant_id=item.variant_id, is_active=True
            )
            if not paid_entitlement(item):
                raise PermissionDenied(
                    "A captured, unrefunded payment is required for this download."
                )
            if (
                item.seller_order.order.placed_at + timedelta(days=asset.access_days)
                <= timezone.now()
            ):
                raise PermissionDenied("The download access period has expired.")
            if (
                DigitalDownload.objects.filter(
                    order_item=item, digital_asset=asset
                ).count()
                >= asset.download_limit
            ):
                raise PermissionDenied("The download limit has been reached.")
            if asset.asset.status != "clean":
                raise PermissionDenied("The file is not currently available.")
            from .models import DigitalOrderFile

            assigned = (
                DigitalOrderFile.objects.filter(order_item=item)
                .select_related("asset")
                .first()
            )
            file_asset = assigned.asset if assigned else asset.asset
            if file_asset.status != "clean":
                raise PermissionDenied("The assigned file is not currently available.")
            response = download_media_asset(file_asset)
            DigitalDownload.objects.create(
                order_item=item, digital_asset=asset, customer=request.user
            )
            response["Cache-Control"] = "private, no-store"
            return response
