"""Issue, cancel, and email GST tax invoices for marketplace orders."""

import logging
import re
from decimal import Decimal

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.utils import timezone

from apps.catalogue.services.tax import is_intra_state
from apps.common.db_locks import row_lock_options
from apps.orders.models import OrderStatus, SellerOrder
from apps.storefront.branding import brand_name, get_branding

from .models import Invoice, InvoiceSequence
from .words import currency_in_words

logger = logging.getLogger(__name__)
CENT = Decimal("0.01")
ZERO = Decimal("0.00")
MAX_EMAIL_ATTEMPTS = 5
NON_INVOICEABLE = {
    OrderStatus.PENDING,
    OrderStatus.PAYMENT_PENDING,
    OrderStatus.PAYMENT_FAILED,
}


def _quantity_text(value):
    """2.000 -> "2", 1.500 -> "1.5" (never scientific notation like 1E+1)."""
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def financial_year(moment):
    """Indian financial year label, April to March, e.g. "2026-27"."""
    start = moment.year if moment.month >= 4 else moment.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def _initials(seller):
    profile = getattr(seller, "seller_profile", None)
    slug = getattr(profile, "store_slug", "") or ""
    words = re.split(r"[^a-z0-9]+", slug.lower())
    return ("".join(word[0] for word in words if word).upper() or "INV")[:5]


def _prefix_for(seller):
    """A stable prefix that no other seller uses, so numbers never collide."""
    previous = (
        InvoiceSequence.objects.filter(seller=seller)
        .order_by("-financial_year")
        .values_list("prefix", flat=True)
        .first()
    )
    if previous:
        return previous
    base = _initials(seller)
    taken = set(
        InvoiceSequence.objects.exclude(seller=seller)
        .filter(prefix__startswith=base)
        .values_list("prefix", flat=True)
    )
    candidate, suffix = base, 2
    while candidate in taken:
        candidate, suffix = f"{base}{suffix}", suffix + 1
    return candidate


def _next_number(seller, moment):
    year = financial_year(moment)
    sequence, _ = InvoiceSequence.objects.select_for_update().get_or_create(
        seller=seller, financial_year=year, defaults={"prefix": _prefix_for(seller)}
    )
    sequence.last_number += 1
    sequence.save(update_fields=("last_number",))
    return year, f"{sequence.prefix}/{year}/{sequence.last_number:05d}"


def _split(tax, supply_type):
    if supply_type == Invoice.SupplyType.INTRA_STATE:
        cgst = (tax / 2).quantize(CENT)
        return {"cgst": cgst, "sgst": tax - cgst, "igst": ZERO}
    if supply_type == Invoice.SupplyType.INTER_STATE:
        return {"cgst": ZERO, "sgst": ZERO, "igst": tax}
    return {"cgst": ZERO, "sgst": ZERO, "igst": tax}


def _supplier(seller_order):
    seller = seller_order.seller
    profile = getattr(seller, "seller_profile", None)
    warehouse = seller_order.warehouse
    identifier = getattr(profile, "tax_identifier", "") or ""
    # Seller KYC currently stores a generic identifier. Only label a matching
    # GSTIN as GSTIN; other registrations must not be mislabelled as Indian GST.
    is_gstin = bool(
        re.fullmatch(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]", identifier)
    )
    return {
        "store_name": getattr(profile, "store_name", "")
        or seller.get_full_name()
        or seller.email,
        "legal_name": getattr(profile, "legal_name", "") or "",
        "gstin": identifier if is_gstin else "",
        "tax_identifier": identifier,
        "tax_identifier_type": "gstin" if is_gstin else "",
        "tax_identifier_label": "GSTIN" if is_gstin else "Tax ID",
        "email": getattr(profile, "support_email", "") or "",
        "address": {
            "line1": warehouse.address_line_1 if warehouse else "",
            "line2": warehouse.address_line_2 if warehouse else "",
            "city": warehouse.city if warehouse else "",
            "state": warehouse.state if warehouse else "",
            "postal_code": warehouse.postal_code if warehouse else "",
            "country_code": warehouse.country_code if warehouse else "IN",
        },
    }


def build_invoice_data(seller_order, supply_type):
    order = seller_order.order
    address = seller_order.invoice_address or {}
    lines = []
    taxable_total = ZERO
    components = {"cgst": ZERO, "sgst": ZERO, "igst": ZERO}
    for index, item in enumerate(
        seller_order.items.select_related("product__category__tax_category").order_by(
            "created_at"
        ),
        1,
    ):
        discount = item.promotion_discount + item.coupon_discount
        taxable = (item.subtotal - discount).quantize(CENT)
        split = _split(item.tax_amount, supply_type)
        for key in components:
            components[key] += split[key]
        taxable_total += taxable
        tax_category = item.product.category.tax_category if item.product_id else None
        variant_title = item.variant_snapshot.get("title") or ""
        lines.append(
            {
                "number": index,
                "description": str(item.product_snapshot.get("name", "Product"))
                + (
                    f" ({variant_title})"
                    if variant_title and variant_title != "Default"
                    else ""
                ),
                "sku": item.variant_snapshot.get("sku", ""),
                "hsn": getattr(tax_category, "hsn_code", "") or "",
                "quantity": _quantity_text(item.quantity),
                "unit_price": str(item.unit_price),
                "discount": str(discount.quantize(CENT)),
                "taxable": str(taxable),
                "tax_rate": str(item.tax_rate),
                "tax_components": item.tax_components,
                "cgst": str(split["cgst"]),
                "sgst": str(split["sgst"]),
                "igst": str(split["igst"]),
                "total": str(item.total),
            }
        )
    tax_total = sum(components.values(), ZERO)
    return {
        "supplier": _supplier(seller_order),
        "buyer": {
            "name": address.get("company_name")
            or address.get("recipient_name")
            or order.user.get_full_name()
            or order.user.email,
            "email": order.guest_email or order.user.email,
            "mobile": address.get("mobile_number", ""),
            "contact_name": address.get("recipient_name", ""),
            "gstin": address.get("gstin", ""),
            "tax_identifier": address.get("tax_identifier", ""),
            "tax_identifier_type": address.get("tax_identifier_type", ""),
            "tax_identifier_label": address.get("tax_identifier_label", ""),
            "tax_country_code": address.get("tax_country_code", ""),
            "address": {
                "line1": address.get("address_line_1", ""),
                "line2": address.get("address_line_2", ""),
                "landmark": address.get("landmark", ""),
                "city": address.get("city", ""),
                "state": address.get("state", ""),
                "postal_code": address.get("postal_code", ""),
                "country_code": address.get("country_code", ""),
            },
        },
        "order_number": order.order_number,
        "package_number": seller_order.seller_order_number,
        "order_date": order.placed_at.isoformat(),
        "payment_method": order.payment_method,
        "currency": order.currency,
        "supply_type": supply_type,
        "place_of_supply": address.get("state", ""),
        "lines": lines,
        "totals": {
            "taxable": str(taxable_total.quantize(CENT)),
            "cgst": str(components["cgst"]),
            "sgst": str(components["sgst"]),
            "igst": str(components["igst"]),
            "tax": str(tax_total.quantize(CENT)),
            "shipping": str(seller_order.shipping_total),
            "grand_total": str(seller_order.grand_total),
        },
        "amount_in_words": currency_in_words(seller_order.grand_total, order.currency),
        "marketplace": brand_name(get_branding()),
    }


def issue_invoice(seller_order):
    """Issue (once) the invoice for a seller order. Safe to call repeatedly."""
    with transaction.atomic():
        locked = (
            SellerOrder.objects.select_for_update(**row_lock_options())
            .select_related("order__user", "seller__seller_profile", "warehouse")
            .get(pk=seller_order.pk)
        )
        existing = Invoice.objects.filter(seller_order=locked).first()
        if existing:
            return existing, False
        if locked.status in NON_INVOICEABLE:
            return None, False
        address = locked.delivery_address or {}
        origin = locked.warehouse
        if (address.get("country_code") or "").upper() != "IN" or (
            origin and origin.country_code.upper() != "IN"
        ):
            supply_type = Invoice.SupplyType.OTHER
        elif is_intra_state(origin.state if origin else "", address.get("state", "")):
            supply_type = Invoice.SupplyType.INTRA_STATE
        else:
            supply_type = Invoice.SupplyType.INTER_STATE
        data = build_invoice_data(locked, supply_type)
        now = timezone.now()
        year, number = _next_number(locked.seller, now)
        totals = data["totals"]
        invoice = Invoice.objects.create(
            seller_order=locked,
            order=locked.order,
            seller=locked.seller,
            number=number,
            financial_year=year,
            supply_type=supply_type,
            place_of_supply=data["place_of_supply"],
            currency=locked.order.currency,
            taxable_total=Decimal(totals["taxable"]),
            cgst_total=Decimal(totals["cgst"]),
            sgst_total=Decimal(totals["sgst"]),
            igst_total=Decimal(totals["igst"]),
            tax_total=Decimal(totals["tax"]),
            shipping_total=Decimal(totals["shipping"]),
            grand_total=Decimal(totals["grand_total"]),
            data={**data, "number": number},
            issued_at=now,
        )
        return invoice, True


def issue_order_invoices(order):
    return [
        invoice
        for invoice, _ in (
            issue_invoice(seller_order) for seller_order in order.seller_orders.all()
        )
        if invoice is not None
    ]


def cancel_invoice_for(seller_order):
    updated = Invoice.objects.filter(
        seller_order=seller_order, status=Invoice.Status.ISSUED
    ).update(status=Invoice.Status.CANCELLED, cancelled_at=timezone.now())
    return bool(updated)


def email_invoices(invoices):
    """Email invoices for one order to the customer as PDF attachments."""
    from .pdf import render_invoice_pdf

    invoices = [
        invoice for invoice in invoices if invoice.status == Invoice.Status.ISSUED
    ]
    if not invoices:
        return False
    order = invoices[0].order
    recipient = order.guest_email or order.user.email
    if not recipient:
        return False
    numbers = ", ".join(invoice.number for invoice in invoices)
    name = order.user.first_name or "there"
    message = EmailMessage(
        subject=f"Your invoice for order {order.order_number}",
        body=(
            f"Hi {name},\n\nThank you for shopping with "
            f"{brand_name(get_branding())}. "
            f"Your tax invoice{'s' if len(invoices) > 1 else ''} ({numbers}) for order "
            f"{order.order_number} {'are' if len(invoices) > 1 else 'is'} attached.\n\n"
            "You can also download invoices any time from My orders.\n"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[recipient],
    )
    if order.guest_email:
        from apps.marketplace.guest_checkout import guest_access_token

        session = order.user.guestcheckoutsession
        origin = (settings.PUBLIC_SITE_URL or "http://localhost:3000").rstrip("/")
        message.body += (
            f"\nPrivate order access (valid for 30 days): "
            f"{origin}/guest/orders/{order.id}?access={guest_access_token(session)}\n"
        )
    for invoice in invoices:
        message.attach(
            f"{invoice.number.replace('/', '-')}.pdf",
            render_invoice_pdf(invoice),
            "application/pdf",
        )
    ids = [invoice.pk for invoice in invoices]
    try:
        message.send(fail_silently=False)
    except Exception as error:  # noqa: BLE001 - recorded and retried by worker
        logger.warning("Invoice email for %s failed: %s", order.order_number, error)
        for invoice in invoices:
            Invoice.objects.filter(pk=invoice.pk).update(
                email_attempts=invoice.email_attempts + 1,
                email_error=type(error).__name__[:255],
            )
        return False
    Invoice.objects.filter(pk__in=ids).update(emailed_at=timezone.now(), email_error="")
    return True


def send_pending_invoice_emails(limit=100):
    """Retry invoices whose email has not been delivered yet."""
    pending = (
        Invoice.objects.filter(
            status=Invoice.Status.ISSUED,
            emailed_at__isnull=True,
            email_attempts__lt=MAX_EMAIL_ATTEMPTS,
        )
        .select_related("order__user")
        .order_by("issued_at")[:limit]
    )
    by_order = {}
    for invoice in pending:
        by_order.setdefault(invoice.order_id, []).append(invoice)
    return sum(1 for invoices in by_order.values() if email_invoices(invoices))
