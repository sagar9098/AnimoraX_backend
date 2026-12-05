import hashlib
import json
from decimal import Decimal

from django.contrib.auth.models import Group
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.models import User
from apps.billing.services import issue_order_invoices
from apps.carts.models import Cart
from apps.carts.services.cart import add_cart_item
from apps.checkout.models import Address
from apps.checkout.services.quote import create_checkout_quote
from apps.finance.services import record_sale
from apps.orders.models import OrderStatus, OrderStatusHistory
from apps.orders.services.creation import create_order_from_quote
from apps.payments.models import Payment, PaymentProvider
from apps.storefront.currency import get_store_currency

from .models import PosHeldCart, PosSale
from .policies import require_feature


@transaction.atomic
def create_pos_sale(
    *,
    operator,
    warehouse,
    items,
    cash_received,
    idempotency_key,
    customer=None,
    payment_method="cash",
    payment_reference="",
    funds_received=False,
    held_cart=None,
):
    require_feature("pos_enabled")
    is_admin = operator.is_superuser or operator.groups.filter(name="admin").exists()
    if not is_admin and warehouse.seller_id != operator.id:
        raise PermissionDenied("Choose your own warehouse.")
    User.objects.select_for_update().get(pk=operator.id)
    if payment_method not in ("cash", "card", "bank"):
        raise ValidationError("Choose cash, card or bank receipt.")
    if payment_method != "cash":
        require_feature("pos_non_cash_enabled")
        if not funds_received or len(payment_reference.strip()) < 3:
            raise ValidationError(
                "Confirm actual receipt of funds and provide the card/bank "
                "receipt reference."
            )
    hold = None
    if held_cart:
        require_feature("pos_holds_enabled")
        hold = PosHeldCart.objects.select_for_update().get(pk=held_cart.pk)
        if hold.operator_id != operator.pk:
            raise PermissionDenied("Resume your own held cart.")
        if hold.status == "discarded":
            raise ValidationError("This held cart was discarded.")
        if hold.warehouse_id != warehouse.pk or hold.customer_id != getattr(
            customer, "pk", None
        ):
            raise ValidationError(
                "Use the customer and warehouse from the resumed held cart."
            )
        idempotency_key = f"pos-held-{hold.pk}"
    if payment_method != "cash":
        cash_received = Decimal(0)
        if (
            Payment.objects.filter(
                provider__code=f"internal-pos-{payment_method}",
                provider_payment_id=payment_reference.strip(),
            ).exists()
            and not PosSale.objects.filter(idempotency_key=idempotency_key).exists()
        ):
            raise ValidationError("This card/bank receipt has already been recorded.")
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "warehouse": str(warehouse.id),
                "customer": str(customer.id) if customer else None,
                "cash": str(cash_received.quantize(Decimal("0.01"))),
                **(
                    {"method": payment_method, "reference": payment_reference.strip()}
                    if payment_method != "cash"
                    else {}
                ),
                "items": sorted(
                    (str(line["variant"].id), str(line["quantity"].normalize()))
                    for line in items
                ),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    existing = (
        PosSale.objects.select_related("order")
        .filter(idempotency_key=idempotency_key)
        .first()
    )
    if existing:
        if existing.operator_id != operator.id:
            raise PermissionDenied("This sale key belongs to another operator.")
        if existing.request_fingerprint != fingerprint:
            raise ValidationError(
                "This sale key was already used for a different sale."
            )
        return existing
    if not warehouse.is_active:
        raise ValidationError("Choose an active warehouse.")
    if customer is None:
        customer, created = User.objects.get_or_create(
            email=f"walkin-{warehouse.seller_id}@pos.animorax.invalid",
            defaults={"is_active": False, "first_name": "Walk-in customer"},
        )
        if created:
            customer.set_unusable_password()
            customer.save(update_fields=("password",))
            customer.groups.add(Group.objects.get(name="customer"))
    User.objects.select_for_update().get(pk=customer.id)
    cart = Cart.objects.create(
        user=customer, status=Cart.Status.POS, currency=get_store_currency()
    )
    for line in items:
        variant = line["variant"]
        if variant.product.seller_id != warehouse.seller_id:
            raise ValidationError("All products must belong to the warehouse seller.")
        add_cart_item(
            cart=cart, variant=variant, quantity=line["quantity"], for_pos=True
        )
    address, _ = Address.objects.get_or_create(
        user=customer,
        label=f"POS {warehouse.code}",
        defaults={
            "recipient_name": customer.get_full_name() or "Walk-in customer",
            "mobile_number": customer.mobile_number or "",
            "address_line_1": getattr(warehouse, "address_line_1", "")
            or "Store collection",
            "city": warehouse.city,
            "state": warehouse.state,
            "postal_code": warehouse.postal_code,
            "country_code": warehouse.country_code,
        },
    )
    quote = create_checkout_quote(
        user=customer,
        cart=cart,
        address=address,
        payment_method=f"pos_{payment_method}",
        collection_warehouse=warehouse,
    )
    if payment_method == "cash" and cash_received < quote.grand_total:
        raise ValidationError("Cash received is less than the order total.")
    order, _ = create_order_from_quote(
        user=customer, quote_id=quote.id, idempotency_key=f"pos-{idempotency_key}"
    )
    provider, _ = PaymentProvider.objects.get_or_create(
        code=f"internal-pos-{payment_method}",
        defaults={
            "name": f"POS {payment_method} receipt",
            "adapter_code": "internal_cash",
            "is_active": False,
            "key_secret_env_var": "INTERNAL_POS_NOT_EXTERNAL",
            "webhook_secret_env_var": "INTERNAL_POS_NOT_EXTERNAL",
        },
    )
    Payment.objects.create(
        order=order,
        provider=provider,
        status="captured",
        amount=order.grand_total,
        currency=order.currency,
        provider_order_id=str(order.id),
        provider_payment_id=payment_reference.strip()
        if payment_method != "cash"
        else str(order.id),
        idempotency_key=f"pos-cash-{order.id}",
        paid_at=timezone.now(),
    )
    for seller_order in order.seller_orders.all():
        seller_order.status = OrderStatus.DELIVERED
        seller_order.save(update_fields=("status", "updated_at"))
        record_sale(seller_order=seller_order)
        OrderStatusHistory.objects.create(
            order=order,
            seller_order=seller_order,
            status="delivered",
            actor=operator,
            note=f"POS {payment_method} receipt recorded; goods collected in store.",
        )
    order.status = OrderStatus.DELIVERED
    order.save(update_fields=("status", "updated_at"))
    OrderStatusHistory.objects.create(
        order=order, status="delivered", actor=operator, note="POS sale completed."
    )
    sale = PosSale.objects.create(
        request_fingerprint=fingerprint,
        order=order,
        operator=operator,
        warehouse=warehouse,
        cash_received=cash_received,
        change_due=cash_received - order.grand_total
        if payment_method == "cash"
        else Decimal(0),
        payment_method=payment_method,
        payment_reference=payment_reference.strip(),
        idempotency_key=idempotency_key,
    )
    issue_order_invoices(order)
    if hold:
        hold.status, hold.sale = "completed", sale
        hold.save(update_fields=("status", "sale", "updated_at"))
    return sale
