import hashlib
import json
import urllib.parse
from decimal import Decimal
from types import SimpleNamespace

from apps.payments.providers.helpers import (
    currency_major_amount,
    currency_minor_amount,
)
from apps.payments.providers.paypal import PayPalPaymentAdapter
from apps.payments.providers.phonepe import PhonePePaymentAdapter
from apps.payments.providers.stripe import StripePaymentAdapter


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


def payment():
    return SimpleNamespace(
        id="12345678-1234-1234-1234-123456789012",
        order_id="87654321-4321-4321-4321-210987654321",
        order=SimpleNamespace(order_number="AX-ORDER-1"),
        attempt_count=1,
        amount=Decimal("310.00"),
        currency="INR",
        provider_order_id="",
        provider_payment_id="",
    )


def refund():
    return SimpleNamespace(
        id="11111111-2222-3333-4444-555555555555",
        idempotency_key="refund-key-1",
        amount=Decimal("100.00"),
        currency="INR",
        reason="Customer return",
    )


def test_stripe_amount_helpers_support_zero_decimal_currencies():
    assert currency_minor_amount(Decimal("310.00"), "JPY") == 310
    assert currency_major_amount(310, "JPY") == Decimal("310.00")
    assert currency_minor_amount(Decimal("310.00"), "USD") == 31000


def test_stripe_hosted_checkout_verification_refund_and_webhook(
    monkeypatch,
):
    monkeypatch.setenv("STRIPE_SECRET", "sk_test_secret")
    monkeypatch.setenv("STRIPE_WEBHOOK", "whsec_test")
    requests = []
    responses = iter(
        (
            {
                "id": "cs_test_1",
                "amount_total": 31000,
                "currency": "inr",
                "payment_status": "unpaid",
                "url": "https://checkout.stripe.test/cs_test_1",
            },
            {
                "id": "cs_test_1",
                "amount_total": 31000,
                "currency": "inr",
                "payment_status": "paid",
                "payment_intent": "pi_test_1",
            },
            {
                "id": "re_test_1",
                "amount": 10000,
                "currency": "inr",
                "status": "succeeded",
            },
        )
    )

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return FakeResponse(next(responses))

    monkeypatch.setattr("apps.payments.providers.stripe.safe_urlopen", fake_urlopen)
    monkeypatch.setattr("time.time", lambda: 1786450000)
    provider = SimpleNamespace(
        key_secret_env_var="STRIPE_SECRET",
        webhook_secret_env_var="STRIPE_WEBHOOK",
        configuration={
            "base_url": "https://api.stripe.test/v1",
            "return_url": "https://shop.example.test/orders/{order_id}",
        },
    )
    item = payment()
    adapter = StripePaymentAdapter()

    created = adapter.create_order(provider, item)
    item.provider_order_id = created.provider_order_id
    verified = adapter.verify_payment(provider, item, "cs_test_1", "")
    item.provider_payment_id = verified.provider_payment_id
    refunded = adapter.create_refund(provider, item, refund())

    create_body = urllib.parse.parse_qs(requests[0][0].data.decode())
    assert create_body["mode"] == ["payment"]
    assert create_body["line_items[0][price_data][unit_amount]"] == ["31000"]
    assert created.checkout_url == "https://checkout.stripe.test/cs_test_1"
    assert verified.provider_payment_id == "pi_test_1"
    assert verified.status == "captured"
    assert refunded.provider_refund_id == "re_test_1"
    assert refunded.status == "processed"

    raw_body = b'{"id":"evt_1","type":"checkout.session.completed"}'
    signed = b"1786450000." + raw_body
    signature = hashlib.sha256
    import hmac

    digest = hmac.new(b"whsec_test", signed, signature).hexdigest()
    assert adapter.verify_webhook(
        provider,
        raw_body,
        f"t=1786450000,v1={digest}",
    )


def test_paypal_orders_capture_refund_and_webhook_normalization(monkeypatch):
    monkeypatch.setenv("PAYPAL_CLIENT", "client-id")
    monkeypatch.setenv("PAYPAL_SECRET", "client-secret")
    monkeypatch.setenv("PAYPAL_WEBHOOK_ID", "webhook-id")
    requests = []
    responses = iter(
        (
            {"access_token": "token-1"},
            {
                "id": "PAYPAL-ORDER-1",
                "status": "PAYER_ACTION_REQUIRED",
                "links": [
                    {
                        "rel": "payer-action",
                        "href": "https://paypal.test/approve/1",
                    }
                ],
            },
            {"access_token": "token-2"},
            {
                "id": "PAYPAL-ORDER-1",
                "purchase_units": [
                    {
                        "payments": {
                            "captures": [
                                {
                                    "id": "CAPTURE-1",
                                    "status": "COMPLETED",
                                    "amount": {
                                        "value": "310.00",
                                        "currency_code": "INR",
                                    },
                                }
                            ]
                        }
                    }
                ],
            },
            {"access_token": "token-3"},
            {
                "id": "REFUND-1",
                "status": "COMPLETED",
                "amount": {"value": "100.00", "currency_code": "INR"},
            },
        )
    )

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return FakeResponse(next(responses))

    monkeypatch.setattr("apps.payments.providers.paypal.safe_urlopen", fake_urlopen)
    provider = SimpleNamespace(
        key_id_env_var="PAYPAL_CLIENT",
        key_secret_env_var="PAYPAL_SECRET",
        webhook_secret_env_var="PAYPAL_WEBHOOK_ID",
        configuration={
            "base_url": "https://api-m.sandbox.paypal.test",
            "return_url": "https://shop.example.test/orders/{order_id}",
        },
    )
    item = payment()
    adapter = PayPalPaymentAdapter()

    created = adapter.create_order(provider, item)
    item.provider_order_id = created.provider_order_id
    verified = adapter.verify_payment(provider, item, "PAYPAL-ORDER-1", "")
    item.provider_payment_id = verified.provider_payment_id
    refunded = adapter.create_refund(provider, item, refund())

    assert created.checkout_url == "https://paypal.test/approve/1"
    assert verified.provider_payment_id == "CAPTURE-1"
    assert verified.status == "captured"
    assert refunded.provider_refund_id == "REFUND-1"
    assert requests[3][0].get_header("Paypal-request-id") == (
        "capture-12345678-1234-1234-1234-123456789012"
    )
    verification_requests = []

    def verify_request(provider_arg, method, path, payload=None, headers=None):
        verification_requests.append((method, path, payload))
        return {"verification_status": "SUCCESS"}

    monkeypatch.setattr(adapter, "_request", verify_request)
    assert adapter.verify_webhook(
        provider,
        b'{"id":"WH-1","event_type":"PAYMENT.CAPTURE.COMPLETED"}',
        "transmission-signature",
        headers={
            "PAYPAL-AUTH-ALGO": "SHA256withRSA",
            "PAYPAL-CERT-URL": "https://api.paypal.com/cert.pem",
            "PAYPAL-TRANSMISSION-ID": "transmission-id",
            "PAYPAL-TRANSMISSION-TIME": "2026-08-12T10:00:00Z",
        },
    )
    assert verification_requests[0][1] == "v1/notifications/verify-webhook-signature"
    assert verification_requests[0][2]["webhook_id"] == "webhook-id"
    normalized = adapter.normalize_webhook(
        {
            "event_type": "PAYMENT.CAPTURE.COMPLETED",
            "resource": {
                "id": "CAPTURE-1",
                "amount": {"value": "310.00", "currency_code": "INR"},
                "supplementary_data": {"related_ids": {"order_id": "PAYPAL-ORDER-1"}},
            },
        }
    )
    assert normalized["event_type"] == "payment.captured"
    assert normalized["major_amount"] is True


def test_phonepe_checkout_status_refund_and_sha_webhook(monkeypatch):
    monkeypatch.setenv("PHONEPE_CLIENT", "client-id")
    monkeypatch.setenv("PHONEPE_SECRET", "client-secret")
    monkeypatch.setenv("PHONEPE_WEBHOOK", "username:password")
    requests = []
    responses = iter(
        (
            {"access_token": "token-1", "token_type": "O-Bearer"},
            {
                "orderId": "OMO-1",
                "state": "PENDING",
                "redirectUrl": "https://phonepe.test/pay/1",
            },
            {"access_token": "token-2", "token_type": "O-Bearer"},
            {
                "orderId": "OMO-1",
                "state": "COMPLETED",
                "amount": 31000,
                "paymentDetails": [
                    {
                        "transactionId": "PHONEPE-TX-1",
                        "state": "COMPLETED",
                    }
                ],
            },
            {"access_token": "token-3", "token_type": "O-Bearer"},
            {"refundId": "PHONEPE-REFUND-1", "amount": 10000, "state": "PENDING"},
        )
    )

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return FakeResponse(next(responses))

    monkeypatch.setattr("apps.payments.providers.phonepe.safe_urlopen", fake_urlopen)
    provider = SimpleNamespace(
        key_id_env_var="PHONEPE_CLIENT",
        key_secret_env_var="PHONEPE_SECRET",
        webhook_secret_env_var="PHONEPE_WEBHOOK",
        configuration={
            "base_url": "https://api-preprod.phonepe.test/apis/pg-sandbox",
            "auth_url": "https://api-preprod.phonepe.test/oauth/token",
            "return_url": "https://shop.example.test/orders/{order_id}",
            "client_version": "1",
        },
    )
    item = payment()
    adapter = PhonePePaymentAdapter()

    created = adapter.create_order(provider, item)
    item.provider_order_id = created.provider_order_id
    verified = adapter.verify_payment(
        provider,
        item,
        created.provider_order_id,
        "",
    )
    item.provider_payment_id = verified.provider_payment_id
    refunded = adapter.create_refund(provider, item, refund())

    assert created.checkout_url == "https://phonepe.test/pay/1"
    assert verified.provider_payment_id == "PHONEPE-TX-1"
    assert verified.status == "captured"
    assert refunded.status == "pending"
    expected = hashlib.sha256(b"username:password").hexdigest()
    assert adapter.verify_webhook(provider, b"{}", expected)
    normalized = adapter.normalize_webhook(
        {
            "event": "checkout.order.completed",
            "payload": {
                "merchantOrderId": created.provider_order_id,
                "amount": 31000,
                "paymentDetails": [
                    {
                        "transactionId": "PHONEPE-TX-1",
                        "state": "COMPLETED",
                    }
                ],
            },
        }
    )
    assert normalized["event_type"] == "payment.captured"
