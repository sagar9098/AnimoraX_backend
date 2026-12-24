import hashlib
import hmac

import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE

from ..credentials import credential, credential_status, stored_credentials
from ..models import PaymentProvider
from ..providers.base import PaymentProviderError
from ..providers.razorpay import RazorpayPaymentAdapter
from ..serializers import PaymentProviderSerializer

pytestmark = pytest.mark.django_db


def payload(**extra):
    return {
        "name": "Stored Razorpay",
        "code": "stored-razorpay",
        "adapter_code": "razorpay",
        "is_active": False,
        "configuration": {"return_url": "https://shop.example/account/orders"},
        "credentials": {
            "key_id": "rzp_test_stored",
            "key_secret": "private-api-value",
            "webhook_secret": "private-webhook-value",
        },
        **extra,
    }


def save_provider(**extra):
    serializer = PaymentProviderSerializer(data=payload(**extra))
    assert serializer.is_valid(), serializer.errors
    return serializer.save()


def test_credentials_encrypted_and_write_only():
    provider = save_provider()
    provider.refresh_from_db()
    ciphertext = bytes(provider.encrypted_credentials)
    assert b"private-api-value" not in ciphertext
    assert b"rzp_test_stored" not in ciphertext
    data = PaymentProviderSerializer(provider).data
    assert "credentials" not in data
    assert "encrypted_credentials" not in data
    assert "private-api-value" not in str(data)
    assert data["credential_status"]["ready"]
    assert data["credential_status"]["fields"]["key_secret"] == "saved"


def test_blank_update_preserves_and_nonblank_update_replaces_only_one_secret():
    provider = save_provider()
    serializer = PaymentProviderSerializer(
        provider,
        data={
            "credentials": {
                "key_id": "",
                "key_secret": "replacement-value",
                "webhook_secret": "",
            }
        },
        partial=True,
    )
    assert serializer.is_valid(), serializer.errors
    provider = serializer.save()
    assert stored_credentials(provider) == {
        "key_id": "rzp_test_stored",
        "key_secret": "replacement-value",
        "webhook_secret": "private-webhook-value",
    }


def test_missing_credentials_block_activation_but_allow_draft():
    serializer = PaymentProviderSerializer(
        data=payload(
            credentials={"key_id": "rzp_test_only"},
            is_active=True,
        )
    )
    assert not serializer.is_valid()
    assert "credentials" in serializer.errors
    provider = save_provider(credentials={"key_id": "rzp_test_only"})
    assert not credential_status(provider)["ready"]


def test_stored_credentials_drive_adapter_and_only_public_key_is_exposed():
    provider = save_provider(is_active=True)
    assert RazorpayPaymentAdapter()._credentials(provider) == (
        "rzp_test_stored",
        "private-api-value",
    )
    body = b'{"event":"payment.captured"}'
    signature = hmac.new(b"private-webhook-value", body, hashlib.sha256).hexdigest()
    assert RazorpayPaymentAdapter().verify_webhook(provider, body, signature)
    response = APIClient().get("/api/v1/payments/configuration/")
    assert response.status_code == 200
    data = str(response.json())
    assert "rzp_test_stored" in data
    assert "private-api-value" not in data
    assert "private-webhook-value" not in data
    assert "encrypted_credentials" not in data


def test_environment_fallback_remains_supported(monkeypatch):
    monkeypatch.setenv("LEGACY_SECRET", "environment-value")
    provider = PaymentProvider(
        key_secret_env_var="LEGACY_SECRET", adapter_code="manual"
    )
    assert credential(provider, "key_secret") == "environment-value"
    assert credential_status(provider)["fields"]["key_secret"] == "environment"


def test_unknown_credentials_rejected_and_bkash_bundle_validated():
    serializer = PaymentProviderSerializer(
        data=payload(credentials={"unknown": "value"})
    )
    assert not serializer.is_valid()
    serializer = PaymentProviderSerializer(
        data=payload(
            adapter_code="bkash",
            credentials={"key_secret": '{"app_key":"only"}'},
        )
    )
    assert not serializer.is_valid()


def test_bkash_partial_update_preserves_other_saved_bundle_fields():
    import json

    provider = save_provider(
        adapter_code="bkash",
        credentials={
            "key_secret": json.dumps(
                {
                    "app_key": "bkash-key",
                    "app_secret": "bkash-secret",
                    "username": "merchant",
                    "password": "original-password",
                }
            )
        },
    )
    serializer = PaymentProviderSerializer(
        provider,
        data={
            "credentials": {
                "key_secret": json.dumps(
                    {"app_key": "", "password": "updated-password"}
                ),
            }
        },
        partial=True,
    )
    assert serializer.is_valid(), serializer.errors
    bundle = json.loads(credential(serializer.save(), "key_secret"))
    assert bundle["app_key"] == "bkash-key"
    assert bundle["password"] == "updated-password"


def test_changed_application_key_fails_closed(settings):
    provider = save_provider()
    settings.SECRET_KEY = "different-application-key"
    assert credential_status(provider)["decryption_error"]
    with pytest.raises(PaymentProviderError):
        credential(provider, "key_secret")


def test_admin_api_saves_without_leaking_and_customer_cannot_read():
    admin = User.objects.create_user(
        email="gateway-admin@example.com", password="test-only"
    )
    admin.groups.add(Group.objects.get(name=ADMIN_ROLE))
    client = APIClient()
    client.force_authenticate(admin)
    response = client.post(
        "/api/v1/admin/payments/providers/", payload(), format="json"
    )
    assert response.status_code == 201, response.data
    assert "private-api-value" not in str(response.data)
    assert response.data["data"]["credential_status"]["ready"]
    customer = User.objects.create_user(
        email="gateway-customer@example.com", password="test-only"
    )
    client.force_authenticate(customer)
    assert client.get("/api/v1/admin/payments/providers/").status_code == 403


def test_legacy_environment_provider_cannot_activate_when_credentials_missing(
    monkeypatch,
):
    monkeypatch.delenv("NOT_CONFIGURED_PAYMENT_SECRET", raising=False)
    monkeypatch.delenv("NOT_CONFIGURED_PAYMENT_WEBHOOK", raising=False)
    serializer = PaymentProviderSerializer(
        data={
            "name": "Incomplete",
            "code": "incomplete",
            "adapter_code": "manual",
            "key_secret_env_var": "NOT_CONFIGURED_PAYMENT_SECRET",
            "webhook_secret_env_var": "NOT_CONFIGURED_PAYMENT_WEBHOOK",
            "is_active": True,
        }
    )
    assert not serializer.is_valid()
    assert "credentials" in serializer.errors
