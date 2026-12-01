from decimal import Decimal

import pytest

from apps.payments.models import Payment
from apps.payments.providers.base import PaymentOrderResult, PaymentVerificationResult
from apps.payments.providers.registry import registry
from apps.payments.tests.test_payment_flow import payment_setup  # noqa: F401


@pytest.fixture
def setup(request):
    return request.getfixturevalue("payment_setup")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "code", ["bkash", "sslcommerz", "liqpay", "paytabs", "paymob", "paytm", "senangpay"]
)
def test_regional_payment_capture_rejects_wrong_amount_and_currency(
    setup, monkeypatch, code
):
    provider = setup["provider"]
    provider.adapter_code = code
    provider.key_id_env_var = "REGIONAL_KEY_ID"
    monkeypatch.setenv("REGIONAL_KEY_ID", "merchant-id")
    provider.save()
    adapter = registry.get(code)
    total = setup["order"].grand_total
    state = {"amount": total - Decimal("1"), "currency": setup["order"].currency}
    monkeypatch.setattr(
        adapter,
        "create_order",
        lambda provider, payment: PaymentOrderResult(
            "regional-ref",
            payment.amount,
            payment.currency,
            checkout_url="https://gateway.example/checkout",
        ),
    )
    monkeypatch.setattr(
        adapter,
        "verify_payment",
        lambda *args: PaymentVerificationResult(
            "regional-ref", "paid-ref", state["amount"], state["currency"], "captured"
        ),
    )
    created = setup["client"].post(
        "/api/v1/payments/",
        {
            "order": str(setup["order"].id),
            "provider": provider.code,
            "idempotency_key": "regional-amount-check",
        },
        format="json",
    )
    assert created.status_code == 201, created.data
    payment = Payment.objects.get(pk=created.data["data"]["id"])
    url = f"/api/v1/payments/{payment.id}/verify/"
    payload = {"provider_payment_id": "regional-ref", "signature": ""}
    assert setup["client"].post(url, payload, format="json").status_code == 400
    payment.refresh_from_db()
    assert payment.status == "created"
    state.update(amount=total, currency="XXX")
    assert setup["client"].post(url, payload, format="json").status_code == 400
    state["currency"] = payment.currency
    for _ in range(2):
        captured = setup["client"].post(url, payload, format="json")
        assert captured.status_code == 200, captured.data
    payment.refresh_from_db()
    assert payment.status == "captured"
    assert payment.transactions.filter(transaction_type="verify").count() == 1
