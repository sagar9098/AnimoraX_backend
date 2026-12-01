import base64
import hashlib
import hmac
import json
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.payments.providers.base import PaymentProviderError
from apps.payments.providers.flutterwave import FlutterwavePaymentAdapter
from apps.payments.providers.hosted import payment_reference
from apps.payments.providers.mercadopago import MercadoPagoPaymentAdapter
from apps.payments.providers.paystack import PaystackPaymentAdapter
from apps.payments.tests.test_hosted_payment_adapters import FakeResponse


@pytest.fixture
def gateway_setup(monkeypatch):
    monkeypatch.setenv("TEST_GATEWAY_SECRET", "api-secret")
    monkeypatch.setenv("TEST_GATEWAY_WEBHOOK", "webhook-secret")
    provider = SimpleNamespace(
        key_secret_env_var="TEST_GATEWAY_SECRET",
        webhook_secret_env_var="TEST_GATEWAY_WEBHOOK",
        configuration={"return_url": "https://shop.example/account/orders/{order_id}"},
    )
    payment = SimpleNamespace(
        id="payment-id",
        order_id="order-id",
        attempt_count=1,
        order=SimpleNamespace(
            order_number="ORDER-1", user=SimpleNamespace(email="buyer@example.com")
        ),
        amount=Decimal("100.00"),
        currency="USD",
        provider_order_id="payment-id-1",
        provider_payment_id="789",
    )
    return provider, payment


@pytest.mark.parametrize(
    "adapter,create_response,verify_response",
    [
        (
            PaystackPaymentAdapter,
            {
                "status": True,
                "data": {
                    "reference": "payment-id-1",
                    "authorization_url": "https://checkout.paystack.com/example",
                },
            },
            {
                "status": True,
                "data": {
                    "id": 789,
                    "reference": "payment-id-1",
                    "status": "success",
                    "amount": 10000,
                    "currency": "USD",
                },
            },
        ),
        (
            FlutterwavePaymentAdapter,
            {
                "status": "success",
                "data": {"link": "https://checkout.flutterwave.com/example"},
            },
            {
                "status": "success",
                "data": {
                    "id": 789,
                    "tx_ref": "payment-id-1",
                    "status": "successful",
                    "amount": 100,
                    "currency": "USD",
                },
            },
        ),
        (
            MercadoPagoPaymentAdapter,
            {"init_point": "https://www.mercadopago.com/checkout/example"},
            {
                "results": [
                    {
                        "id": 789,
                        "external_reference": "payment-id-1",
                        "status": "approved",
                        "transaction_amount": 100,
                        "currency_id": "USD",
                    }
                ]
            },
        ),
    ],
)
def test_hosted_checkout_and_server_verification(
    gateway_setup, monkeypatch, adapter, create_response, verify_response
):
    provider, payment = gateway_setup
    responses = iter([create_response, verify_response])
    calls = []

    def transport(request, timeout):
        calls.append(request)
        assert request.get_header("Authorization") == "Bearer api-secret"
        return FakeResponse(next(responses))

    monkeypatch.setattr("apps.payments.providers.hosted.urlopen", transport)
    instance = adapter()
    result = instance.create_order(provider, payment)
    assert result.provider_order_id == payment_reference(payment)
    assert result.checkout_url.startswith("https://")
    verified = instance.verify_payment(provider, payment, payment.provider_order_id, "")
    assert verified.amount == payment.amount
    assert verified.provider_payment_id == "789"
    assert verified.status == "captured"
    with pytest.raises(PaymentProviderError, match="payment_reference_mismatch"):
        instance.verify_payment(provider, payment, "another-order", "")
    assert len(calls) == 2
    payment.attempt_count = 2
    assert payment_reference(payment) != result.provider_order_id


def test_paystack_signatures_and_replay(gateway_setup):
    provider, _ = gateway_setup
    adapter = PaystackPaymentAdapter()
    raw = b'{"event":"ping"}'
    legacy = hmac.new(b"api-secret", raw, hashlib.sha512).hexdigest()
    assert adapter.verify_webhook(provider, raw, legacy)
    timestamp = str(int(time.time()))
    signature = hmac.new(
        b"webhook-secret", timestamp.encode() + b"." + raw, hashlib.sha512
    ).hexdigest()
    assert adapter.verify_webhook(
        provider,
        raw,
        "",
        {"Paystack-Signature": f"t={timestamp},v1=whk_test:{signature}"},
    )
    with pytest.raises(PaymentProviderError):
        adapter.verify_webhook(provider, raw + b" ", legacy)
    with pytest.raises(PaymentProviderError):
        adapter.verify_webhook(
            provider, raw, "", {"Paystack-Signature": f"t=1,v1=whk_test:{signature}"}
        )


def test_flutterwave_signature_never_accepts_forged_body(gateway_setup):
    provider, _ = gateway_setup
    adapter = FlutterwavePaymentAdapter()
    raw = b'{"event":"charge.completed"}'
    signature = base64.b64encode(
        hmac.new(b"webhook-secret", raw, hashlib.sha256).digest()
    ).decode()
    assert adapter.verify_webhook(
        provider, raw, "", {"flutterwave-signature": signature}
    )
    assert adapter.verify_webhook(provider, raw, "", {"verif-hash": "webhook-secret"})
    with pytest.raises(PaymentProviderError):
        adapter.verify_webhook(
            provider, raw + b" ", "", {"flutterwave-signature": signature}
        )


def test_mercadopago_signature_binds_query_and_body_resource(gateway_setup):
    provider, _ = gateway_setup
    adapter = MercadoPagoPaymentAdapter()
    raw = json.dumps({"type": "payment", "data": {"id": "789"}}).encode()
    timestamp = str(int(time.time()))
    manifest = f"id:789;request-id:request-1;ts:{timestamp};"
    digest = hmac.new(b"webhook-secret", manifest.encode(), hashlib.sha256).hexdigest()
    signature = f"ts={timestamp},v1={digest}"
    headers = {"X-Request-Id": "request-1", "X-Mp-Data-Id": "789"}
    assert adapter.verify_webhook(provider, raw, signature, headers)
    with pytest.raises(PaymentProviderError):
        adapter.verify_webhook(
            provider, raw.replace(b"789", b"999"), signature, headers
        )


@pytest.mark.parametrize(
    "adapter,response",
    [
        (
            PaystackPaymentAdapter,
            {
                "status": True,
                "data": {
                    "id": 55,
                    "amount": 2500,
                    "currency": "USD",
                    "status": "processed",
                },
            },
        ),
        (
            FlutterwavePaymentAdapter,
            {
                "status": "success",
                "data": {"id": 55, "amount_refunded": 25, "status": "completed"},
            },
        ),
        (MercadoPagoPaymentAdapter, {"id": 55, "amount": 25, "status": "approved"}),
    ],
)
def test_gateway_refund_amounts(gateway_setup, monkeypatch, adapter, response):
    provider, payment = gateway_setup
    refund = SimpleNamespace(
        id="refund-1",
        idempotency_key="refund-key",
        amount=Decimal("25.00"),
        currency="USD",
        reason="Return",
    )
    monkeypatch.setattr(
        "apps.payments.providers.hosted.urlopen",
        lambda request, timeout: FakeResponse(response),
    )
    result = adapter().create_refund(provider, payment, refund)
    assert result.amount == refund.amount
    assert result.status == "processed"
