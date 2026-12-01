import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.checkout.models import Address
from apps.checkout.services.quote import CheckoutOwnershipError, create_checkout_quote
from apps.engagement.models import ProductReview
from apps.marketplace.customer_communications import subscription_token
from apps.marketplace.models import NewsletterSubscriber
from apps.orders.models import OrderItem
from apps.orders.services.creation import create_order_from_quote
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


def test_subscription_requires_consent_and_confirmation(
    settings, django_capture_on_commit_callbacks
):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    client = APIClient()
    url = "/api/v1/marketplace/newsletter/"
    assert (
        client.post(url, {"email": "reader@example.com", "consent": False}).status_code
        == 400
    )
    with django_capture_on_commit_callbacks(execute=True):
        assert (
            client.post(
                url, {"email": "reader@example.com", "consent": True}
            ).status_code
            == 202
        )
    subscriber = NewsletterSubscriber.objects.get()
    assert subscriber.status == "pending"
    assert len(mail.outbox) == 1
    token = subscription_token(subscriber, "confirm")
    response = client.post(url + "confirm/", {"token": token})
    assert response.status_code == 200
    subscriber.refresh_from_db()
    assert subscriber.status == "subscribed"
    unsubscribe = subscription_token(subscriber, "unsubscribe")
    assert client.post(url + "unsubscribe/", {"token": unsubscribe}).status_code == 200
    assert client.post(url + "confirm/", {"token": token}).status_code == 400


def test_billing_ownership_and_snapshot():
    data = build_order_setup()
    foreign = Address.objects.create(
        user=data["sellers"][0],
        recipient_name="Other",
        mobile_number="+919876543212",
        address_line_1="Other street",
        city="Delhi",
        state="Delhi",
        postal_code="110001",
    )
    with pytest.raises(CheckoutOwnershipError):
        create_checkout_quote(
            user=data["customer"],
            cart=data["cart"],
            address=data["address"],
            billing_address=foreign,
            payment_method="cod",
        )
    billing = Address.objects.create(
        user=data["customer"],
        recipient_name="Billing recipient",
        mobile_number="+919876543213",
        address_line_1="Invoice street",
        city="Udaipur",
        state="Rajasthan",
        postal_code="313001",
    )
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        billing_address=billing,
        payment_method="cod",
    )
    order, _ = create_order_from_quote(
        user=data["customer"], quote_id=quote.pk, idempotency_key="billing-test"
    )
    billing.address_line_1 = "Changed later"
    billing.save()
    assert order.billing_address_snapshot["address_line_1"] == "Invoice street"
    assert order.address_snapshot["address_line_1"] != "Invoice street"


def test_reply_seller_isolation_and_public_visibility():
    data = build_order_setup()
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="cod",
    )
    order, _ = create_order_from_quote(
        user=data["customer"], quote_id=quote.pk, idempotency_key="reply-test"
    )
    item = OrderItem.objects.filter(seller_order__order=order).first()
    review = ProductReview.objects.create(
        customer=data["customer"],
        product=item.product,
        order_item=item,
        rating=5,
        status="approved",
        body="Good product",
    )
    client = APIClient()
    url = f"/api/v1/marketplace/reviews/{review.pk}/replies/"
    assert client.get(url).status_code == 200
    stranger = User.objects.create_user(email="stranger@example.com")
    client.force_authenticate(stranger)
    assert client.post(url, {"body": "Injected reply"}).status_code == 403
    client.force_authenticate(item.product.seller)
    response = client.post(url, {"body": "Thank you for your feedback!"})
    assert response.status_code == 201
    reply_id = response.data["data"]["id"]
    client.force_authenticate(data["customer"])
    assert (
        client.patch(url + str(reply_id) + "/", {"body": "Changed"}).status_code == 403
    )
    client.force_authenticate(None)
    assert client.get(url).data["data"]["count"] == 1
