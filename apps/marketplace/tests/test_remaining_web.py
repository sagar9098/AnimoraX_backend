from datetime import timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory

from apps.accounts.models import User
from apps.checkout.services.quote import CheckoutUnavailable, create_checkout_quote
from apps.marketplace.ai_history import shopping_context
from apps.marketplace.editorial import publish_due_translations
from apps.marketplace.models import (
    AIConversation,
    AIMessage,
    BlogCategory,
    Broadcast,
    ContentPage,
    ContentTranslation,
    CurrencyRate,
    DigitalCreator,
    NewsletterDelivery,
    NewsletterSubscriber,
)
from apps.marketplace.notifications import process_broadcasts
from apps.orders.services.creation import create_order_from_quote
from apps.orders.tests.factories import build_order_setup
from apps.promotions.models import Coupon

pytestmark = pytest.mark.django_db


def test_shipping_coupon_and_foreign_quote_balance_and_locked_exchange():
    data = build_order_setup()
    base = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="online",
    )
    coupon = Coupon.objects.create(
        code="FREIGHT",
        name="Free freight",
        applies_to="shipping",
        discount_type="percentage",
        value=100,
        cost_bearer="platform",
    )
    data["cart"].coupon = coupon
    data["cart"].save()
    rate = CurrencyRate.objects.create(
        base_currency=base.currency,
        code="USD",
        name="US dollar",
        symbol="$",
        rate="0.0123",
        checkout_enabled=True,
    )
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="online",
        currency="USD",
    )
    assert quote.currency == "USD"
    assert (
        quote.grand_total
        == quote.subtotal
        - quote.discount_total
        + quote.tax_total
        + quote.shipping_total
    )
    assert quote.grand_total == sum(
        row.grand_total for row in quote.seller_quotes.all()
    )
    assert (
        Decimal(quote.pricing_snapshot["shipping_coupon"]["total"])
        == quote.shipping_total
    )
    rate.rate = Decimal("99")
    rate.save()
    order, _ = create_order_from_quote(
        user=data["customer"],
        quote_id=quote.pk,
        idempotency_key="foreign-freight-order",
    )
    assert order.currency == "USD" and order.grand_total == quote.grand_total
    assert order.pricing_snapshot["exchange"]["rate"] == "0.0123000000"


def test_unavailable_currency_and_foreign_wallet_are_rejected():
    data = build_order_setup()
    for method in ("online", "wallet"):
        with pytest.raises(CheckoutUnavailable):
            create_checkout_quote(
                user=data["customer"],
                cart=data["cart"],
                address=data["address"],
                payment_method=method,
                currency="ZZZ",
            )


def test_ai_context_is_owned_and_bounded():
    data = build_order_setup()
    conversation = AIConversation.objects.create(user=data["customer"], title="Private")
    for index in range(12):
        AIMessage.objects.create(
            conversation=conversation, role="user", content=f"Question {index}"
        )
    request = APIRequestFactory().post("/")
    request.user = data["customer"]
    history = shopping_context(request, conversation.pk)
    assert len(history) == 10 and history[0]["content"] == "Question 2"
    request.user = data["sellers"][0]
    from rest_framework.exceptions import ValidationError

    with pytest.raises(ValidationError):
        shopping_context(request, conversation.pk)


def test_newsletter_rechecks_consent_and_does_not_replay(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    for index, status in enumerate(("subscribed", "pending", "unsubscribed")):
        NewsletterSubscriber.objects.create(
            email=f"subscriber{index}@example.com",
            status=status,
            consent_text="News",
            consent_at=timezone.now(),
            confirmed_at=timezone.now() if status == "subscribed" else None,
        )
    campaign = Broadcast.objects.create(
        subject="News",
        body="Our new range",
        audience="newsletter",
        channel="email",
        scheduled_at=timezone.now(),
    )
    assert process_broadcasts() == 1
    assert process_broadcasts() == 0
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ["subscriber0@example.com"]
    assert "unsubscribe" in mail.outbox[0].body
    assert (
        NewsletterDelivery.objects.filter(broadcast=campaign, status="sent").count()
        == 1
    )


def test_translated_draft_is_private_and_inactive_category_hidden():
    category = BlogCategory.objects.create(name="News", slug="news")
    page = ContentPage.objects.create(
        title="Live",
        body="Live body",
        slug="live",
        kind="blog",
        published=True,
        blog_category=category,
    )
    translation = ContentTranslation.objects.create(
        page=page,
        locale="fr",
        title="Bonjour",
        draft_data={"title": "Future title"},
        draft_publish_at=timezone.now() + timedelta(hours=1),
    )
    client = APIClient()
    url = "/api/v1/marketplace/content/live/?locale=fr"
    assert client.get(url).data["data"]["title"] == "Bonjour"
    assert "draft_data" not in client.get(url).data["data"]
    assert publish_due_translations() == 0
    translation.draft_publish_at = timezone.now() - timedelta(seconds=1)
    translation.save()
    assert publish_due_translations() == 1
    assert client.get(url).data["data"]["title"] == "Future title"
    assert (
        client.post(
            "/api/v1/marketplace/content/live/visit/", {}, format="json"
        ).status_code
        == 204
    )
    page.refresh_from_db()
    assert page.click_count == 1
    category.is_active = False
    category.save()
    assert client.get(url).status_code == 404


def test_digital_admin_can_edit_but_seller_cannot_use_admin_route():
    data = build_order_setup()
    creator = DigitalCreator.objects.create(seller=data["sellers"][0], name="Original")
    url = f"/api/v1/admin/marketplace/digital-creators/{creator.pk}/"
    client = data["client"]
    client.force_authenticate(data["sellers"][0])
    assert client.patch(url, {"name": "Changed"}, format="json").status_code == 403
    admin = User.objects.create_superuser(
        email="digital-admin@example.com", password="Test-only-password-123"
    )
    client.force_authenticate(admin)
    assert client.patch(url, {"name": "Changed"}, format="json").status_code == 200
    creator.refresh_from_db()
    assert creator.name == "Changed" and creator.seller == data["sellers"][0]
