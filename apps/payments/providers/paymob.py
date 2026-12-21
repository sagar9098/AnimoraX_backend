import hashlib
import hmac
from urllib.parse import urlencode

from .base import PaymentOrderResult, PaymentProviderError, RefundResult
from .helpers import (
    checkout_url,
    currency_major_amount,
    currency_minor_amount,
    environment_secret,
)
from .regional import RegionalAdapter, callback_url, decode_payload, request_json


class PaymobAdapter(RegionalAdapter):
    hosts = {
        "eg": "accept.paymob.com",
        "om": "oman.paymob.com",
        "sa": "ksa.paymob.com",
        "ae": "uae.paymob.com",
    }

    def base(self, provider):
        region = provider.configuration.get("region", "eg")
        if region not in self.hosts:
            raise PaymentProviderError("invalid_gateway_region")
        return "https://" + self.hosts[region]

    def create_order(self, provider, payment):
        methods = provider.configuration.get("payment_methods", [])
        if not methods or not all(
            isinstance(item, int) and item > 0 for item in methods
        ):
            raise PaymentProviderError("payment_methods_required")
        user = payment.order.user
        address = getattr(payment.order, "address_snapshot", {})
        data = request_json(
            self.base(provider) + "/v1/intention/",
            {
                "amount": currency_minor_amount(payment.amount, payment.currency),
                "currency": payment.currency,
                "payment_methods": methods,
                "billing_data": {
                    "first_name": user.first_name or "Customer",
                    "last_name": user.last_name or "Customer",
                    "email": user.email,
                    "phone_number": user.mobile_number,
                    "street": address.get("address_line_1", "NA"),
                    "city": address.get("city", "NA"),
                    "state": address.get("state", "NA"),
                    "country": provider.configuration.get("billing_country", "EGY"),
                    "building": "NA",
                    "floor": "NA",
                    "apartment": "NA",
                },
                "special_reference": str(payment.id),
                "notification_url": callback_url(provider),
                "redirection_url": checkout_url(provider, payment),
            },
            {"Authorization": "Token " + self.secret(provider)},
        )
        if not data.get("intention_order_id") or not data.get("client_secret"):
            raise PaymentProviderError("checkout_creation_failed")
        url = (
            self.base(provider)
            + "/unifiedcheckout/?"
            + urlencode(
                {
                    "publicKey": self.key_id(provider),
                    "clientSecret": data["client_secret"],
                }
            )
        )
        return PaymentOrderResult(
            str(data["intention_order_id"]),
            payment.amount,
            payment.currency,
            checkout_url=url,
        )

    def verified(self, provider, reference):
        raise PaymentProviderError("awaiting_signed_payment_callback")

    def create_refund(self, provider, payment, refund):
        if not str(payment.provider_payment_id).isdigit():
            raise PaymentProviderError("payment_reference_missing")
        expected_amount = currency_minor_amount(refund.amount, refund.currency)
        data = request_json(
            self.base(provider) + "/api/acceptance/void_refund/refund",
            {
                "transaction_id": str(payment.provider_payment_id),
                "amount_cents": str(expected_amount),
            },
            {"Authorization": "Token " + self.secret(provider)},
        )
        try:
            if data.get("error_occured") is True or (
                data.get("success") is not True and data.get("pending") is not True
            ):
                raise PaymentProviderError("refund_failed")
            if (
                not str(data["id"]).isdigit()
                or int(data["amount_cents"]) != expected_amount
                or str(data["currency"]).upper() != refund.currency.upper()
                or data.get("is_refund") is not True
                or str(data.get("parent_transaction"))
                != str(payment.provider_payment_id)
            ):
                raise PaymentProviderError("invalid_provider_response")
            return RefundResult(
                str(data["id"]),
                refund.amount,
                refund.currency,
                "pending" if data.get("pending") is True else "processed",
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        data = decode_payload(raw_body).get("obj", {})
        fields = (
            "amount_cents",
            "created_at",
            "currency",
            "error_occured",
            "has_parent_transaction",
            "id",
            "integration_id",
            "is_3d_secure",
            "is_auth",
            "is_capture",
            "is_refunded",
            "is_standalone_payment",
            "is_voided",
            "order.id",
            "owner",
            "pending",
            "source_data.pan",
            "source_data.sub_type",
            "source_data.type",
            "success",
        )
        values = []
        try:
            for field in fields:
                value = data
                for key in field.split("."):
                    value = value[key]
                values.append(
                    str(value).lower() if isinstance(value, bool) else str(value)
                )
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_signature") from error
        secret = environment_secret(
            provider.webhook_secret_env_var, "credentials_unavailable"
        )
        expected = hmac.new(
            secret.encode(), "".join(values).encode(), hashlib.sha512
        ).hexdigest()
        if not hmac.compare_digest(expected, signature or ""):
            raise PaymentProviderError("invalid_signature")
        return True

    def verified_webhook(self, provider, payload):
        data = payload["obj"]
        if data.get("is_refund") is True:
            if (
                data.get("success") is not True
                or data.get("pending") is not False
                or data.get("error_occured") is not False
            ):
                return {"event_type": "refund.pending"}
            try:
                return {
                    "event_type": "refund.processed",
                    "provider_refund_id": str(data["id"]),
                    "amount": str(
                        currency_major_amount(data["amount_cents"], data["currency"])
                    ),
                    "currency": data["currency"],
                    "major_amount": True,
                }
            except (KeyError, TypeError, ValueError, ArithmeticError) as error:
                raise PaymentProviderError("invalid_provider_response") from error
        if (
            data.get("success") is not True
            or any(
                data.get(field) is not False
                for field in ("pending", "error_occured", "is_refunded", "is_voided")
            )
            or not (
                data.get("is_capture") is True
                or data.get("is_standalone_payment") is True
            )
        ):
            return {"event_type": "payment.pending"}
        return {
            "event_type": "payment.captured",
            "provider_order_id": str(data["order"]["id"]),
            "provider_payment_id": str(data["id"]),
            "amount": str(
                currency_major_amount(data["amount_cents"], data["currency"])
            ),
            "currency": data["currency"],
            "status": "captured",
            "major_amount": True,
        }
