from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE, CUSTOMER_ROLE
from apps.billing.models import Invoice
from apps.billing.services import financial_year, send_pending_invoice_emails
from apps.billing.words import rupees_in_words
from apps.catalogue.models import TaxCategory, TaxRule
from apps.catalogue.services.tax import TaxResolver
from apps.orders.models import Order, OrderStatus, OrderStatusHistory
from apps.orders.tests.factories import build_order_setup
from apps.shipping.models import ShippingServiceArea

pytestmark = pytest.mark.django_db


def place_order(setup, capture, key="billing-order"):
    with capture(execute=True):
        quote = setup["client"].post(
            "/api/v1/checkout/quotes/",
            {"address": str(setup["address"].id), "payment_method": "cod"},
            format="json",
        )
        assert quote.status_code == 201, quote.json()
        response = setup["client"].post(
            "/api/v1/orders/",
            {"checkout_quote": quote.json()["data"]["id"], "idempotency_key": key},
            format="json",
        )
    assert response.status_code == 201, response.json()
    return Order.objects.get(pk=response.json()["data"]["id"]), quote.json()["data"]


# --- Tax rules -----------------------------------------------------------------


def test_most_specific_active_rule_wins():
    category = TaxCategory.objects.create(name="Apparel", code="apparel", rate="12.00")
    TaxRule.objects.create(tax_category=category, country_code="IN", rate="5.00")
    TaxRule.objects.create(
        tax_category=category, country_code="IN", state="Rajasthan", rate="3.00"
    )
    TaxRule.objects.create(
        tax_category=category,
        country_code="IN",
        rate="28.00",
        valid_from=date.today() + timedelta(days=30),
    )
    TaxRule.objects.create(
        tax_category=category, country_code="IN", rate="1.00", is_active=False
    )

    resolve = lambda **d: TaxResolver(d).rate_for(category)  # noqa: E731
    assert resolve(country_code="IN", state="rajasthan") == Decimal("3.00")
    assert resolve(country_code="IN", state="Kerala") == Decimal("5.00")
    assert resolve(country_code="US", state="CA") == Decimal("12.00")
    assert TaxResolver(None).rate_for(category) == Decimal("12.00")
    assert TaxResolver({}).rate_for(None) == Decimal("0.00")


@pytest.mark.parametrize(
    ("country_code", "region", "rate"),
    [("IN", "Rajasthan", "5.00"), ("CA", "Ontario", "7.25")],
)
def test_checkout_and_order_use_the_destination_tax_rule(
    django_capture_on_commit_callbacks, country_code, region, rate
):
    setup = build_order_setup()
    address = setup["address"]
    address.country_code = country_code
    address.state = region
    address.save(update_fields=("country_code", "state"))
    ShippingServiceArea.objects.filter(provider__code="order-manual").update(
        country_code=country_code, state=region.lower()
    )
    for variant in setup["variants"]:
        variant.country_of_origin = "IN"
        variant.hs_code = "610910"
        variant.length = variant.width = variant.height = Decimal("10.00")
        variant.save(
            update_fields=("country_of_origin", "hs_code", "length", "width", "height")
        )
    category = setup["variants"][0].product.category
    TaxRule.objects.create(
        tax_category=category.tax_category,
        country_code=country_code,
        state=region,
        rate=rate,
    )
    order, quote = place_order(setup, django_capture_on_commit_callbacks)

    items = list(order.seller_orders.first().items.all())
    assert {item.tax_rate for item in items} == {Decimal(rate)}
    assert Decimal(quote["tax_total"]) == order.tax_total


# --- Invoices -------------------------------------------------------------------


def test_confirmed_order_issues_and_emails_one_invoice_per_seller(
    django_capture_on_commit_callbacks, mailoutbox
):
    setup = build_order_setup()
    order, _ = place_order(setup, django_capture_on_commit_callbacks)

    invoices = list(order.invoices.order_by("number"))
    assert len(invoices) == order.seller_orders.count() == 2
    year = financial_year(timezone.now())
    for invoice in invoices:
        assert invoice.number.endswith(f"/{year}/00001")
        assert invoice.emailed_at is not None
        assert invoice.grand_total == invoice.seller_order.grand_total
        assert (
            invoice.taxable_total + invoice.tax_total + invoice.shipping_total
            == invoice.grand_total
        )
    # Same-state delivery (Jaipur -> Udaipur, Rajasthan) splits CGST + SGST.
    intra = invoices[0]
    assert intra.supply_type == Invoice.SupplyType.INTRA_STATE
    assert intra.cgst_total + intra.sgst_total == intra.tax_total
    assert intra.igst_total == 0

    assert len(mailoutbox) == 1
    message = mailoutbox[0]
    assert message.to == [setup["customer"].email]
    assert order.order_number in message.subject
    assert len(message.attachments) == 2
    name, content, mimetype = message.attachments[0]
    assert mimetype == "application/pdf" and content.startswith(b"%PDF")


def test_numbers_are_sequential_per_seller_and_inter_state_uses_igst(
    django_capture_on_commit_callbacks,
):
    setup = build_order_setup()
    place_order(setup, django_capture_on_commit_callbacks, key="first")
    setup["address"].state = "Gujarat"
    setup["address"].city = "Ahmedabad"
    setup["address"].save()
    from apps.shipping.models import ShippingServiceArea

    ShippingServiceArea.objects.update(state="", city="", postal_code="")
    from apps.carts.models import Cart, CartItem

    cart = Cart.objects.create(user=setup["customer"])
    CartItem.objects.create(cart=cart, variant=setup["variants"][0], quantity="1.000")
    second, _ = place_order(setup, django_capture_on_commit_callbacks, key="second")

    seller = setup["sellers"][0]
    numbers = list(
        Invoice.objects.filter(seller=seller)
        .order_by("issued_at")
        .values_list("number", flat=True)
    )
    assert [number[-5:] for number in numbers] == ["00001", "00002"]
    inter = second.invoices.get()
    assert inter.supply_type == Invoice.SupplyType.INTER_STATE
    assert inter.igst_total == inter.tax_total and inter.cgst_total == 0


def test_cancelling_the_order_cancels_its_invoices(
    django_capture_on_commit_callbacks,
):
    setup = build_order_setup()
    order, _ = place_order(setup, django_capture_on_commit_callbacks)
    OrderStatusHistory.objects.create(order=order, status=OrderStatus.CANCELLED)
    assert set(order.invoices.values_list("status", flat=True)) == {"cancelled"}
    # Cancelled invoices are kept, never deleted.
    assert order.invoices.count() == 2


def test_failed_email_is_recorded_and_retried(
    django_capture_on_commit_callbacks, mailoutbox
):
    setup = build_order_setup()
    with patch(
        "apps.billing.services.EmailMessage.send", side_effect=OSError("smtp down")
    ):
        order, _ = place_order(setup, django_capture_on_commit_callbacks)
    invoice = order.invoices.first()
    assert invoice.emailed_at is None and invoice.email_attempts == 1
    assert order.status == OrderStatus.CONFIRMED

    assert send_pending_invoice_emails() == 1
    assert len(mailoutbox) == 1
    assert not order.invoices.filter(emailed_at__isnull=True).exists()


def test_invoice_access_and_pdf_download(django_capture_on_commit_callbacks):
    setup = build_order_setup()
    order, _ = place_order(setup, django_capture_on_commit_callbacks)
    invoice = order.invoices.order_by("number").first()

    listed = setup["client"].get(f"/api/v1/invoices/?order={order.id}")
    assert listed.status_code == 200
    assert len(listed.json()["data"]) == 2
    pdf = setup["client"].get(f"/api/v1/invoices/{invoice.id}/pdf/")
    assert pdf.status_code == 200
    assert pdf["Content-Type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    assert "attachment" in pdf["Content-Disposition"]

    seller_client = APIClient()
    seller_client.force_authenticate(invoice.seller)
    scoped = seller_client.get(
        f"/api/v1/invoices/?seller_orders={invoice.seller_order_id}"
    ).json()["data"]
    assert [entry["number"] for entry in scoped] == [invoice.number]
    assert seller_client.get("/api/v1/invoices/?seller_orders=nope").status_code == 400
    assert seller_client.get(f"/api/v1/invoices/{invoice.id}/pdf/").status_code == 200

    stranger = User.objects.create_user(email="x@example.com", password="Strong-1!x")
    stranger.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    other = APIClient()
    other.force_authenticate(stranger)
    assert other.get(f"/api/v1/invoices/{invoice.id}/pdf/").status_code == 404
    assert other.get("/api/v1/invoices/").json()["data"] == []
    assert APIClient().get("/api/v1/invoices/").status_code == 401

    admin = User.objects.create_user(email="a@example.com", password="Strong-1!x")
    admin.groups.add(Group.objects.get(name=ADMIN_ROLE))
    admin_client = APIClient()
    admin_client.force_authenticate(admin)
    assert len(admin_client.get("/api/v1/invoices/").json()["data"]) == 2


def test_customer_can_request_invoice_email_again(
    django_capture_on_commit_callbacks, mailoutbox
):
    setup = build_order_setup()
    order, _ = place_order(setup, django_capture_on_commit_callbacks)
    invoice = order.invoices.first()
    mailoutbox.clear()
    response = setup["client"].post(f"/api/v1/invoices/{invoice.id}/email/")
    assert response.status_code == 200, response.json()
    assert len(mailoutbox) == 1


def test_amount_in_words_uses_indian_numbering():
    assert rupees_in_words("433.81") == (
        "Rupees Four Hundred Thirty Three and Eighty One Paise Only"
    )
    assert rupees_in_words("12345678") == (
        "Rupees One Crore Twenty Three Lakh Forty Five Thousand "
        "Six Hundred Seventy Eight Only"
    )
    assert rupees_in_words("0") == "Rupees Zero Only"
    assert financial_year(timezone.datetime(2027, 3, 31)) == "2026-27"
    assert financial_year(timezone.datetime(2027, 4, 1)) == "2027-28"


def test_backfill_does_not_email_old_orders_unless_asked(
    django_capture_on_commit_callbacks, mailoutbox
):
    from django.core.management import call_command

    setup = build_order_setup()
    order, _ = place_order(setup, django_capture_on_commit_callbacks)
    order.invoices.all().delete()
    mailoutbox.clear()
    call_command("issue_missing_invoices")
    assert order.invoices.count() == 2
    assert send_pending_invoice_emails() == 0
    assert mailoutbox == []
