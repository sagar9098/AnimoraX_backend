import hashlib
import hmac
import json
from decimal import Decimal

import pytest

from apps.payments.models import Payment
from apps.payments.tests.test_hosted_payment_adapters import FakeResponse
from apps.payments.tests.test_payment_flow import payment_setup  # noqa: F401


@pytest.fixture
def setup(request):
    return request.getfixturevalue("payment_setup")


@pytest.mark.django_db
@pytest.mark.parametrize("adapter", ["paystack", "flutterwave", "mercadopago"])
def test_gateway_api_verifies_amount_and_does_not_publish_secrets(
    setup, monkeypatch, adapter
):
    provider = setup["provider"]
    provider.adapter_code = adapter
    provider.configuration = {
        "return_url": "https://shop.example/account/orders/{order_id}"
    }
    provider.save()
    actual_amount = setup["order"].grand_total
    state = {"reference": "", "underpaid": True}

    def transport(request, timeout):
        if request.method == "POST":
            data = json.loads(request.data)
            state["reference"] = (
                data.get("reference")
                or data.get("tx_ref")
                or data["external_reference"]
            )
            if adapter == "paystack":
                return FakeResponse(
                    {
                        "status": True,
                        "data": {
                            "reference": state["reference"],
                            "authorization_url": "https://checkout.paystack.com/test",
                        },
                    }
                )
            if adapter == "flutterwave":
                return FakeResponse(
                    {
                        "status": "success",
                        "data": {"link": "https://checkout.flutterwave.com/test"},
                    }
                )
            return FakeResponse({"init_point": "https://www.mercadopago.com/test"})
        paid = actual_amount - Decimal("1") if state["underpaid"] else actual_amount
        if adapter == "paystack":
            return FakeResponse(
                {
                    "status": True,
                    "data": {
                        "id": 789,
                        "reference": state["reference"],
                        "status": "success",
                        "amount": int(paid * 100),
                        "currency": setup["order"].currency,
                    },
                }
            )
        if adapter == "flutterwave":
            return FakeResponse(
                {
                    "status": "success",
                    "data": {
                        "id": 789,
                        "tx_ref": state["reference"],
                        "status": "successful",
                        "amount": str(paid),
                        "currency": setup["order"].currency,
                    },
                }
            )
        return FakeResponse(
            {
                "results": [
                    {
                        "id": 789,
                        "external_reference": state["reference"],
                        "status": "approved",
                        "transaction_amount": str(paid),
                        "currency_id": setup["order"].currency,
                    }
                ]
            }
        )

    monkeypatch.setattr("apps.payments.providers.hosted.urlopen", transport)
    configuration = setup["client"].get("/api/v1/payments/configuration/")
    assert configuration.status_code == 200
    assert provider.key_secret_env_var not in json.dumps(configuration.json())
    created = setup["client"].post(
        "/api/v1/payments/",
        {
            "order": str(setup["order"].id),
            "provider": provider.code,
            "idempotency_key": "hosted-new-gateway",
        },
        format="json",
    )
    assert created.status_code == 201, created.json()
    payment = Payment.objects.get(pk=created.json()["data"]["id"])
    url = f"/api/v1/payments/{payment.id}/verify/"
    body = {"provider_payment_id": payment.provider_order_id, "signature": ""}
    rejected = setup["client"].post(url, body, format="json")
    assert rejected.status_code == 400, rejected.json()
    payment.refresh_from_db()
    assert payment.status != Payment.Status.CAPTURED
    state["underpaid"] = False
    verified = setup["client"].post(url, body, format="json")
    assert verified.status_code == 200, verified.json()
    assert verified.json()["data"]["status"] == "captured"


@pytest.mark.django_db
def test_paystack_webhook_headers_capture_and_duplicate_event_is_safe(
    setup, monkeypatch
):
    provider = setup["provider"]
    provider.adapter_code = "paystack"
    provider.save()
    # Existing manual initialization gives an isolated pending payment to capture.
    payment = Payment.objects.create(
        order=setup["order"],
        provider=provider,
        amount=setup["order"].grand_total,
        currency=setup["order"].currency,
        idempotency_key="webhook-payment",
        provider_order_id="reference-1",
        status="created",
    )
    monkeypatch.setattr(
        "apps.payments.providers.hosted.urlopen",
        lambda request, timeout: FakeResponse(
            {
                "status": True,
                "data": {
                    "id": 789,
                    "reference": "reference-1",
                    "status": "success",
                    "amount": int(payment.amount * 100),
                    "currency": payment.currency,
                },
            }
        ),
    )
    raw = json.dumps(
        {"event": "charge.success", "data": {"reference": "reference-1"}}
    ).encode()
    signature = hmac.new(b"phase9-payment-secret", raw, hashlib.sha512).hexdigest()
    url = f"/api/v1/payments/webhooks/{provider.code}/"
    bad = setup["client"].post(
        url, raw, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE="invalid"
    )
    assert bad.status_code == 403
    for _ in range(2):
        response = setup["client"].post(
            url,
            raw,
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE=signature,
        )
        assert response.status_code == 200, response.json()
    payment.refresh_from_db()
    assert payment.status == "captured"
    assert payment.transactions.filter(transaction_type="verify").count() == 1
