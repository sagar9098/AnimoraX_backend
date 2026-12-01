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

from .models import PosSale
from .policies import require_feature


@transaction.atomic
def create_pos_sale(
    *, operator, warehouse, items, cash_received, idempotency_key, customer=None
):
    require_feature("pos_enabled")
    is_admin = operator.is_superuser or operator.groups.filter(name="admin").exists()
    if not is_admin and warehouse.seller_id != operator.id:
        raise PermissionDenied("Choose your own warehouse.")
    User.objects.select_for_update().get(pk=operator.id)
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "warehouse": str(warehouse.id),
                "customer": str(customer.id) if customer else None,
                "cash": str(cash_received.quantize(Decimal("0.01"))),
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
    previous_cart = (
        Cart.objects.select_for_update().filter(user=customer, status="active").first()
    )
    if previous_cart:
        Cart.objects.filter(pk=previous_cart.id).update(status="abandoned")
    cart = Cart.objects.create(user=customer)
    for line in items:
        variant = line["variant"]
        if variant.product.seller_id != warehouse.seller_id:
            raise ValidationError("All products must belong to the warehouse seller.")
        add_cart_item(cart=cart, variant=variant, quantity=line["quantity"])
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
        payment_method="pos_cash",
        collection_warehouse=warehouse,
    )
    if cash_received < quote.grand_total:
        raise ValidationError("Cash received is less than the order total.")
    order, _ = create_order_from_quote(
        user=customer, quote_id=quote.id, idempotency_key=f"pos-{idempotency_key}"
    )
    provider, _ = PaymentProvider.objects.get_or_create(
        code="internal-pos-cash",
        defaults={
            "name": "POS cash",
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
        provider_payment_id=str(order.id),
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
            note="POS cash received and goods collected in store.",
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
        change_due=cash_received - order.grand_total,
        idempotency_key=idempotency_key,
    )
    issue_order_invoices(order)
    if previous_cart:
        Cart.objects.filter(pk=previous_cart.id).update(status="active")
    return sale
