from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.payments.providers.base import PaymentProviderError
from apps.payments.providers.paymob import PaymobAdapter


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setenv("PAYMOB_REFUND_TEST_SECRET", "synthetic-secret")
    provider = SimpleNamespace(
        configuration={"region": "eg"}, key_secret_env_var="PAYMOB_REFUND_TEST_SECRET"
    )
    payment = SimpleNamespace(provider_payment_id="123456")
    refund = SimpleNamespace(amount=Decimal("10.00"), currency="EGP")
    response = {
        "id": 234567,
        "parent_transaction": 123456,
        "amount_cents": 1000,
        "currency": "EGP",
        "success": True,
        "pending": False,
        "is_refund": True,
    }
    return provider, payment, refund, response


@pytest.mark.parametrize("pending", [False, True])
def test_paymob_refund_uses_documented_endpoint_and_minor_amount(
    context, monkeypatch, pending
):
    provider, payment, refund, response = context
    response.update(pending=pending, success=not pending)

    def transport(url, payload, headers):
        assert url == "https://accept.paymob.com/api/acceptance/void_refund/refund"
        assert payload == {"transaction_id": "123456", "amount_cents": "1000"}
        assert headers == {"Authorization": "Token synthetic-secret"}
        return response

    monkeypatch.setattr("apps.payments.providers.paymob.request_json", transport)
    result = PaymobAdapter().create_refund(provider, payment, refund)
    assert result.provider_refund_id == "234567"
    assert result.status == ("pending" if pending else "processed")


@pytest.mark.parametrize(
    "changes",
    [
        {"success": False},
        {"error_occured": True},
        {"amount_cents": 1001},
        {"currency": "USD"},
        {"parent_transaction": 999},
        {"is_refund": False},
        {"id": None},
    ],
)
def test_paymob_refund_rejects_failed_or_mismatched_response(
    context, monkeypatch, changes
):
    provider, payment, refund, response = context
    response.update(changes)
    monkeypatch.setattr(
        "apps.payments.providers.paymob.request_json", lambda *args: response
    )
    with pytest.raises(PaymentProviderError):
        PaymobAdapter().create_refund(provider, payment, refund)


def test_successful_refund_callback_reconciles_pending_refund(context):
    provider, _, _, response = context
    response["error_occured"] = False
    event = PaymobAdapter().verified_webhook(provider, {"obj": response})
    assert event == {
        "event_type": "refund.processed",
        "provider_refund_id": "234567",
        "amount": "10.00",
        "currency": "EGP",
        "major_amount": True,
    }


def test_pending_refund_callback_does_not_capture_order(context):
    provider, _, _, response = context
    response.update(pending=True, error_occured=False)
    assert PaymobAdapter().verified_webhook(provider, {"obj": response}) == {
        "event_type": "refund.pending"
    }
