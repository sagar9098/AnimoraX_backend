import hashlib
import hmac
import json
import uuid
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlparse

import paytmchecksum
import pytest
from rest_framework.test import APIRequestFactory

from apps.payments.providers.base import PaymentProviderError
from apps.payments.providers.launch import HostedLaunchView
from apps.payments.providers.registry import registry


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setenv("REGIONAL_KEY_ID", "123456")
    monkeypatch.setenv("REGIONAL_SECRET", "1234567890123456")
    monkeypatch.setenv("REGIONAL_HMAC", "callback-secret")
    provider = SimpleNamespace(
        key_id_env_var="REGIONAL_KEY_ID",
        key_secret_env_var="REGIONAL_SECRET",
        webhook_secret_env_var="REGIONAL_HMAC",
        configuration={
            "return_url": "https://store.example/account/orders/{order_id}",
            "callback_url": "https://api.example/api/v1/payments/callbacks/test/",
            "sandbox": True,
            "payment_methods": [123],
        },
    )
    user = SimpleNamespace(
        id=uuid.uuid4(),
        email="buyer@example.com",
        first_name="Test",
        last_name="Buyer",
        mobile_number="+8801712345678",
        get_full_name=lambda: "Test Buyer",
    )
    payment = SimpleNamespace(
        id=uuid.uuid4(),
        order_id=uuid.uuid4(),
        order=SimpleNamespace(user=user, address_snapshot={}),
        amount=Decimal("100.00"),
        currency="BDT",
        attempt_count=1,
        provider_order_id="",
        provider_payment_id="paid-1",
    )
    return provider, payment


@pytest.mark.parametrize(
    "code", ["bkash", "sslcommerz", "liqpay", "paytabs", "paytm", "paymob", "senangpay"]
)
def test_regional_checkout_and_signed_server_verification(context, monkeypatch, code):
    provider, payment = context
    adapter = registry.get(code)
    if code == "bkash":
        monkeypatch.setenv(
            "REGIONAL_SECRET",
            json.dumps(
                {
                    "app_key": "app",
                    "app_secret": "app-secret",
                    "username": "merchant",
                    "password": "server-password",
                }
            ),
        )
    elif code == "paytm":
        payment.currency = "INR"
    elif code == "senangpay":
        payment.currency = "MYR"
    elif code == "liqpay":
        payment.currency = "UAH"
    elif code == "paymob":
        payment.currency = "EGP"
    state = {"reference": "", "underpaid": False}

    def response(url, payload=None, headers=None, **kwargs):
        reference = state["reference"]
        total = "99.00" if state["underpaid"] else "100.00"
        if code == "sslcommerz":
            if url.endswith("api.php"):
                state["reference"] = payload["tran_id"]
                return {
                    "status": "SUCCESS",
                    "GatewayPageURL": "https://sandbox.sslcommerz.com/checkout",
                }
            return {
                "element": [
                    {
                        "tran_id": reference,
                        "status": "VALID",
                        "risk_level": "0",
                        "bank_tran_id": "paid-1",
                        "currency_amount": total,
                        "currency_type": payment.currency,
                    }
                ]
            }
        if code == "bkash":
            if url.endswith("token/grant"):
                return {"id_token": "oauth-token", "expires_in": 3600}
            if url.endswith("create"):
                state["reference"] = "bkash-payment-1"
                return {
                    "statusCode": "0000",
                    "paymentID": state["reference"],
                    "bkashURL": "https://sandbox.bka.sh/checkout",
                }
            return {
                "statusCode": "0000",
                "paymentID": reference,
                "transactionStatus": "Completed",
                "trxID": "paid-1",
                "amount": total,
                "currency": payment.currency,
            }
        if code == "liqpay":
            return {
                "order_id": payload
                and json.loads(__import__("base64").b64decode(payload["data"]))[
                    "order_id"
                ],
                "status": "success",
                "public_key": "123456",
                "payment_id": "paid-1",
                "amount": total,
                "currency": payment.currency,
            }
        if code == "paytabs":
            if url.endswith("request"):
                state["reference"] = "tabs-payment-1"
                return {
                    "tran_ref": state["reference"],
                    "redirect_url": "https://secure-global.paytabs.com/checkout",
                }
            return {
                "tran_ref": reference,
                "payment_result": {"response_status": "A"},
                "tran_type": "Sale",
                "cart_amount": total,
                "cart_currency": payment.currency,
            }
        if code == "paymob":
            assert headers["Authorization"].startswith("Token ")
            return {
                "intention_order_id": 123,
                "client_secret": "checkout-public-secret",
            }
        if code == "paytm":
            assert paytmchecksum.verifySignature(
                json.dumps(payload["body"], separators=(",", ":")),
                "1234567890123456",
                payload["head"]["signature"],
            )
            if "initiateTransaction" in url:
                state["reference"] = payload["body"]["orderId"]
                body = {
                    "resultInfo": {"resultStatus": "S"},
                    "txnToken": "checkout-token",
                }
            else:
                body = {
                    "resultInfo": {"resultStatus": "TXN_SUCCESS"},
                    "orderId": reference,
                    "mid": "123456",
                    "txnId": "paid-1",
                    "txnAmount": total,
                }
            signature = paytmchecksum.generateSignature(
                json.dumps(body, separators=(",", ":")), "1234567890123456"
            )
            return {"body": body, "head": {"signature": signature}}
        raise AssertionError(url)

    monkeypatch.setattr(
        f"apps.payments.providers.{code}.request_json",
        response,
        raising=code != "senangpay",
    )
    created = adapter.create_order(provider, payment)
    assert created.amount == payment.amount
    assert created.checkout_url.startswith("https://")
    assert "server-password" not in created.checkout_url
    assert "1234567890123456" not in created.checkout_url
    payment.provider_order_id = created.provider_order_id
    state["reference"] = created.provider_order_id
    if code in {"liqpay", "paytm"}:
        token = parse_qs(urlparse(created.checkout_url).query)["token"][0]
        launch = HostedLaunchView.as_view()(
            APIRequestFactory().get("/", {"token": token})
        )
        assert launch.status_code == 200
        assert b'method="post"' in launch.content
        assert (
            HostedLaunchView.as_view()(
                APIRequestFactory().get("/", {"token": token + "tamper"})
            ).status_code
            == 400
        )
    if code not in {"paymob", "senangpay"}:
        verified = adapter.verify_payment(
            provider, payment, created.provider_order_id, ""
        )
        assert verified.amount == Decimal("100.00")
        assert verified.status == "captured"
        with pytest.raises(PaymentProviderError):
            adapter.verify_payment(provider, payment, "wrong-reference", "")
        state["underpaid"] = True
        assert adapter.verify_payment(
            provider, payment, created.provider_order_id, ""
        ).amount == Decimal("99.00")


@pytest.mark.parametrize("code", ["paytabs", "liqpay", "paytm", "senangpay"])
def test_signed_callbacks_reject_tampered_payload(context, code):
    provider, _ = context
    adapter = registry.get(code)
    if code == "paytabs":
        raw = b'{"tran_ref":"transaction-1"}'
        signature = hmac.new(b"1234567890123456", raw, hashlib.sha256).hexdigest()
        assert adapter.verify_webhook(provider, raw, signature)
        with pytest.raises(PaymentProviderError):
            adapter.verify_webhook(provider, raw + b" ", signature)
        return
    if code == "liqpay":
        data = adapter.signed(
            provider, {"order_id": "transaction-1", "status": "success"}
        )
        raw = urlencode(data).encode()
        assert adapter.verify_webhook(provider, raw, "")
        data["data"] += "A"
    elif code == "paytm":
        data = {"ORDERID": "transaction-1", "STATUS": "TXN_SUCCESS"}
        data["CHECKSUMHASH"] = paytmchecksum.generateSignature(data, "1234567890123456")
        raw = urlencode(data).encode()
        assert adapter.verify_webhook(provider, raw, "")
        data["STATUS"] = "TXN_FAILURE"
    else:
        data = {
            "status_id": "1",
            "order_id": "transaction-1",
            "transaction_id": "paid-1",
            "msg": "Paid",
        }
        text = "1234567890123456" + "".join(data.values())
        data["hash"] = hmac.new(
            b"1234567890123456", text.encode(), hashlib.sha256
        ).hexdigest()
        assert adapter.verify_webhook(provider, urlencode(data).encode(), "")
        data["status_id"] = "0"
    with pytest.raises(PaymentProviderError):
        adapter.verify_webhook(provider, urlencode(data).encode(), "")


def test_paymob_hmac_binds_amount_and_does_not_capture_authorization(context):
    provider, _ = context
    adapter = registry.get("paymob")
    fields = {
        "amount_cents": 10000,
        "created_at": "2026-11-30T12:00:00",
        "currency": "EGP",
        "error_occured": False,
        "has_parent_transaction": False,
        "id": 123,
        "integration_id": 123,
        "is_3d_secure": True,
        "is_auth": False,
        "is_capture": False,
        "is_refunded": False,
        "is_standalone_payment": True,
        "is_voided": False,
        "order": {"id": 987},
        "owner": 456,
        "pending": False,
        "source_data": {"pan": "2346", "sub_type": "MasterCard", "type": "card"},
        "success": True,
    }
    values = [
        10000,
        fields["created_at"],
        "EGP",
        "false",
        "false",
        123,
        123,
        "true",
        "false",
        "false",
        "false",
        "true",
        "false",
        987,
        456,
        "false",
        "2346",
        "MasterCard",
        "card",
        "true",
    ]
    signature = hmac.new(
        b"callback-secret", "".join(map(str, values)).encode(), hashlib.sha512
    ).hexdigest()
    raw = json.dumps({"obj": fields}).encode()
    assert adapter.verify_webhook(provider, raw, signature)
    normalized = adapter.verified_webhook(provider, {"obj": fields})
    assert normalized["amount"] == "100.00"
    fields["amount_cents"] = 1
    with pytest.raises(PaymentProviderError):
        adapter.verify_webhook(
            provider, json.dumps({"obj": fields}).encode(), signature
        )
    fields["is_standalone_payment"] = False
    fields["is_auth"] = True
    assert (
        adapter.verified_webhook(provider, {"obj": fields})["event_type"]
        != "payment.captured"
    )
