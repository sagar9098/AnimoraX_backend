import hashlib
import hmac
import json
from decimal import Decimal
from types import SimpleNamespace

from apps.payments.providers.razorpay import RazorpayPaymentAdapter


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


def test_razorpay_adapter_uses_server_contract_and_refund_idempotency(
    monkeypatch,
):
    monkeypatch.setenv("RAZORPAY_TEST_KEY_ID", "rzp_test_key")
    monkeypatch.setenv("RAZORPAY_TEST_KEY_SECRET", "razorpay-test-secret")
    requests = []
    responses = iter(
        (
            {
                "id": "order_gateway_1",
                "amount": 31000,
                "currency": "INR",
                "status": "created",
            },
            {
                "id": "pay_gateway_1",
                "order_id": "order_gateway_1",
                "amount": 31000,
                "currency": "INR",
                "status": "captured",
            },
            {
                "id": "rfnd_gateway_1",
                "amount": 10000,
                "currency": "INR",
                "status": "processed",
            },
        )
    )

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return FakeResponse(next(responses))

    monkeypatch.setattr("apps.payments.providers.razorpay.safe_urlopen", fake_urlopen)
    provider = SimpleNamespace(
        key_id_env_var="RAZORPAY_TEST_KEY_ID",
        key_secret_env_var="RAZORPAY_TEST_KEY_SECRET",
        configuration={"base_url": "https://api.razorpay.test/v1"},
    )
    payment = SimpleNamespace(
        id="internal-payment-id",
        order_id="internal-order-id",
        order=SimpleNamespace(order_number="AX-ORDER-1"),
        attempt_count=2,
        amount=Decimal("310.00"),
        currency="INR",
        provider_order_id="order_gateway_1",
        provider_payment_id="pay_gateway_1",
    )
    adapter = RazorpayPaymentAdapter()

    created = adapter.create_order(provider, payment)
    signature = hmac.new(
        b"razorpay-test-secret",
        b"order_gateway_1|pay_gateway_1",
        hashlib.sha256,
    ).hexdigest()
    verified = adapter.verify_payment(
        provider,
        payment,
        "pay_gateway_1",
        signature,
    )
    refunded = adapter.create_refund(
        provider,
        payment,
        SimpleNamespace(
            id="internal-refund-id",
            idempotency_key="refund-idempotency-1",
            amount=Decimal("100.00"),
            currency="INR",
            reason="Test refund",
        ),
    )

    create_request, timeout = requests[0]
    create_body = json.loads(create_request.data.decode())
    assert create_request.full_url == "https://api.razorpay.test/v1/orders"
    assert timeout == 10
    assert create_body["amount"] == 31000
    assert create_body["receipt"] == "AX-ORDER-1-2"
    assert created.provider_order_id == "order_gateway_1"
    assert verified.status == "captured"
    refund_request, _ = requests[2]
    assert refund_request.get_header("X-refund-idempotency") == "refund-idempotency-1"
    assert refunded.provider_refund_id == "rfnd_gateway_1"
