"""Populate shipment allocations and replace legacy manual placeholder labels."""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.shipping.models import Shipment, ShipmentItem, ShippingLabel
from apps.shipping.providers.base import ShipmentCreationResult, ShipmentRequest
from apps.shipping.services.labels import manual_label, save_label
from apps.shipping.services.packages import package_snapshot
from apps.shipping.services.shipments import _shipment_inputs


class Command(BaseCommand):
    help = "Backfill shipment items, packages and PDFs without booking carriers."

    def handle(self, *args, **options):
        count = 0
        for shipment in Shipment.objects.exclude(provider=None).select_related(
            "provider", "seller_order__order", "seller_order__warehouse"
        ):
            with transaction.atomic():
                rate, items = _shipment_inputs(shipment.seller_order)
                for item in items:
                    ShipmentItem.objects.get_or_create(
                        shipment=shipment,
                        order_item_id=item["order_item_id"],
                        defaults={"quantity": item["quantity"], "snapshot": item},
                    )
                if not shipment.package_snapshot:
                    shipment.package_snapshot = package_snapshot(
                        rate.weight, rate.length, rate.width, rate.height
                    )
                    shipment.save(update_fields=("package_snapshot",))
                if not shipment.labels.exists() and shipment.tracking_number:
                    if shipment.provider.adapter_code == "manual":
                        request = ShipmentRequest(
                            internal_shipment_id=str(shipment.id),
                            seller_order=shipment.seller_order,
                            warehouse=shipment.seller_order.warehouse,
                            destination=rate.destination,
                            items=items,
                            declared_value=rate.declared_value,
                        )
                        save_label(
                            ShipmentCreationResult(
                                provider_shipment_id=shipment.provider_shipment_id,
                                tracking_number=shipment.tracking_number,
                                label_content=manual_label(
                                    shipment.provider, request, shipment.tracking_number
                                ),
                            ),
                            shipment=shipment,
                        )
                    elif shipment.label_url.startswith("https://"):
                        ShippingLabel.objects.create(
                            shipment=shipment,
                            external_url=shipment.label_url,
                            format=shipment.label_format,
                        )
                count += 1
        from apps.returns.models import ReversePickup
        from apps.returns.services import _shipping_inputs, _warehouse_destination

        for pickup in ReversePickup.objects.exclude(provider=None).select_related(
            "provider",
            "return_request__seller_order__warehouse",
            "return_request__order",
        ):
            if pickup.labels.exists() or not pickup.tracking_number:
                continue
            if pickup.provider.adapter_code == "manual":
                seller_order = pickup.return_request.seller_order
                _, _, _, _, items = _shipping_inputs(pickup.return_request)
                request = ShipmentRequest(
                    internal_shipment_id=str(pickup.id),
                    seller_order=seller_order,
                    warehouse=seller_order.warehouse,
                    origin=pickup.return_request.order.address_snapshot,
                    destination=_warehouse_destination(seller_order.warehouse),
                    items=items,
                    declared_value=0,
                    reverse=True,
                )
                save_label(
                    ShipmentCreationResult(
                        provider_shipment_id=pickup.provider_shipment_id,
                        tracking_number=pickup.tracking_number,
                        label_content=manual_label(
                            pickup.provider, request, pickup.tracking_number
                        ),
                    ),
                    reverse_pickup=pickup,
                )
            elif pickup.label_url.startswith("https://"):
                ShippingLabel.objects.create(
                    reverse_pickup=pickup,
                    external_url=pickup.label_url,
                    format=pickup.label_format,
                )
        self.stdout.write(
            self.style.SUCCESS(
                f"Backfilled {count} shipments. No carrier bookings made."
            )
        )
