import json
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Group
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.shipping.commerce_api import AccountSerializer
from apps.shipping.credentials import apply_credentials, payload, schema, status, stored
from apps.shipping.models import ShippingAccount, ShippingProvider
from apps.shipping.providers.base import ShippingProviderError
from apps.shipping.providers.registry import registry
from apps.shipping.serializers import ShippingProviderSerializer
from apps.shipping.services.accounts import bind_account


@pytest.mark.parametrize(
    "adapter", [code for code in registry.codes() if code.endswith("_native")]
)
def test_every_direct_adapter_has_distinct_required_fields(adapter):
    owner = SimpleNamespace(
        adapter_code=adapter,
        credential_env_var="",
        webhook_secret_env_var="",
        encrypted_credentials=b"",
    )
    fields = schema(adapter)["fields"]
    credentials = {
        f["key"]: "1234567890"
        if f["key"] == "account_number"
        else "synthetic-" + f["key"]
        for f in fields
        if f["required"]
    }
    owner.encrypted_credentials = apply_credentials(owner, adapter, credentials)
    assert schema(adapter)["mode"] == "direct"
    assert status(owner)["ready"]
    assert all(
        value.encode() not in bytes(owner.encrypted_credentials)
        for value in credentials.values()
    )
    assert stored(owner) == credentials
    assert payload(owner)


def test_corrupt_ciphertext_fails_closed_and_never_falls_back_to_global_env(
    monkeypatch,
):
    monkeypatch.setenv("CARRIER_TEST_TOKEN", "environment-token")
    owner = SimpleNamespace(
        adapter_code="shippo_native",
        credential_env_var="CARRIER_TEST_TOKEN",
        encrypted_credentials=b"corrupt",
    )
    with pytest.raises(ShippingProviderError, match="credentials_unavailable"):
        payload(owner)
    assert status(owner)["decryption_error"]


@pytest.mark.django_db
def test_masked_response_blank_preservation_rotation_and_health_reset():
    serializer = ShippingProviderSerializer(
        data={
            "name": "Direct Shippo",
            "code": "direct-shippo",
            "adapter_code": "shippo_native",
            "credentials": {"api_token": "test-secret-token"},
        }
    )
    assert serializer.is_valid(), serializer.errors
    provider = serializer.save()
    provider.health_status = "healthy"
    provider.save()
    original = bytes(provider.encrypted_credentials)
    serialized = ShippingProviderSerializer(provider).data
    assert "credentials" not in serialized and "encrypted_credentials" not in serialized
    assert "test-secret-token" not in json.dumps(serialized)
    blank = ShippingProviderSerializer(
        provider, data={"credentials": {"api_token": ""}}, partial=True
    )
    assert blank.is_valid(), blank.errors
    blank.save()
    assert bytes(provider.encrypted_credentials) == original
    assert provider.health_status == "healthy"
    rotate = ShippingProviderSerializer(
        provider, data={"credentials": {"api_token": "new-token"}}, partial=True
    )
    assert rotate.is_valid(), rotate.errors
    rotate.save()
    assert payload(provider) == "new-token"
    assert provider.health_status == "unknown"


@pytest.mark.django_db
def test_partial_store_credentials_never_borrow_platform_secret():
    seller = User.objects.create_user(
        email="carrier-seller@example.com", password="synthetic-password"
    )
    provider = ShippingProvider.objects.create(
        name="DHL", code="dhl-creds", adapter_code="dhl_express_native"
    )
    provider.encrypted_credentials = apply_credentials(
        provider,
        provider.adapter_code,
        {
            "username": "platform-user",
            "password": "platform-secret",
            "account_number": "platform-account",
        },
    )
    provider.save()
    serializer = AccountSerializer(
        data={
            "seller": seller.pk,
            "provider": provider.pk,
            "name": "Own DHL",
            "credentials": {"username": "own-user"},
            "is_active": False,
        }
    )
    assert serializer.is_valid(), serializer.errors
    account = serializer.save()
    account.is_active = True
    account.save()
    bound = bind_account(provider, seller.id, account)
    assert stored(bound) == {"username": "own-user"}
    assert not status(account)["ready"]
    assert "platform-secret" not in payload(bound)


@pytest.mark.django_db
def test_store_account_accepts_native_fields_and_returns_only_safe_status():
    seller = User.objects.create_user(
        email="carrier-store@example.com", password="synthetic-password"
    )
    provider = ShippingProvider.objects.create(
        name="Shippo", code="own-shippo", adapter_code="shippo_native"
    )
    serializer = AccountSerializer(
        data={
            "seller": seller.pk,
            "provider": provider.pk,
            "name": "Own Shippo",
            "credentials": {"api_token": "own-secret"},
        }
    )
    assert serializer.is_valid(), serializer.errors
    account = serializer.save()
    assert account.credential_env_var.startswith(
        "SHIPPING_STORE_" + seller.pk.hex.upper()
    )
    assert status(account)["ready"]
    assert "own-secret" not in json.dumps(AccountSerializer(account).data, default=str)
    assert ShippingAccount.objects.get(pk=account.pk).encrypted_credentials


@pytest.mark.django_db
def test_secret_key_change_is_reported_without_overwriting_ciphertext():
    owner = ShippingProvider.objects.create(
        name="Saved", code="saved-key", adapter_code="shippo_native"
    )
    owner.encrypted_credentials = apply_credentials(
        owner, owner.adapter_code, {"api_token": "secret"}
    )
    owner.save()
    with override_settings(SECRET_KEY="a-different-server-key"):
        assert status(owner)["decryption_error"]
        serializer = ShippingProviderSerializer(
            owner, data={"credentials": {"api_token": "replacement"}}, partial=True
        )
        assert not serializer.is_valid()
        assert "credentials" in serializer.errors


@pytest.mark.django_db
def test_safe_settings_merge_preserves_other_configuration_and_rejects_secret_keys():
    provider = ShippingProvider.objects.create(
        name="Settings",
        code="settings-carrier",
        adapter_code="sendcloud_native",
        configuration={"other": "keep"},
    )
    serializer = ShippingProviderSerializer(
        provider,
        data={
            "settings": {"shipping_option_code": "postnl:standard", "contract_id": 517}
        },
        partial=True,
    )
    assert serializer.is_valid(), serializer.errors
    serializer.save()
    assert provider.configuration["other"] == "keep"
    assert serializer.data["carrier_settings"] == {
        "shipping_option_code": "postnl:standard",
        "contract_id": 517,
    }
    invalid = ShippingProviderSerializer(
        provider, data={"settings": {"private_key": "leak"}}, partial=True
    )
    assert not invalid.is_valid()


@pytest.mark.django_db
def test_seller_cannot_read_platform_credentials_or_admin_schema():
    seller = User.objects.create_user(
        email="unauthorized-carrier@example.com", password="synthetic-password"
    )
    seller.groups.add(Group.objects.get(name="seller"))
    provider = ShippingProvider.objects.create(
        name="Platform", code="platform-carrier", adapter_code="shippo_native"
    )
    provider.encrypted_credentials = apply_credentials(
        provider, provider.adapter_code, {"api_token": "platform-secret"}
    )
    provider.save()
    client = APIClient()
    client.force_authenticate(seller)
    assert (
        client.get("/api/v1/admin/shipping/providers/credential-schema/").status_code
        == 403
    )
    response = client.get("/api/v1/shipping/store/providers/")
    assert response.status_code == 200
    assert "platform-secret" not in response.content.decode()
    assert response.json()["data"][0]["credential_schema"]["mode"] == "direct"


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["dhl-express-native", "DHL-EXPRESS-NATIVE"])
def test_duplicate_carrier_code_returns_actionable_field_error(code):
    provider = ShippingProvider.objects.create(
        name="Existing DHL",
        code="dhl-express-native",
        adapter_code="dhl_express_native",
    )
    serializer = ShippingProviderSerializer(
        data={
            "name": "Another DHL",
            "code": code,
            "adapter_code": "dhl_express_native",
            "is_active": False,
        }
    )
    assert not serializer.is_valid()
    assert "Edit the existing provider" in str(serializer.errors["code"])
    assert "ship_provider_code_ci_uniq" not in str(serializer.errors)
    assert ShippingProvider.objects.get(pk=provider.pk).name == "Existing DHL"


@pytest.mark.django_db
def test_duplicate_created_after_validation_is_still_reported_as_field_error():
    from rest_framework.exceptions import ValidationError

    serializer = ShippingProviderSerializer(
        data={
            "name": "New manual",
            "code": "concurrent-code",
            "adapter_code": "manual",
        }
    )
    assert serializer.is_valid(), serializer.errors
    ShippingProvider.objects.create(
        name="Concurrent provider", code="concurrent-code", adapter_code="manual"
    )
    with pytest.raises(ValidationError) as failure:
        serializer.save()
    assert "code" in failure.value.detail
    assert "already exists" in str(failure.value.detail)
    assert ShippingProvider.objects.filter(code="concurrent-code").count() == 1


@pytest.mark.django_db
def test_edit_existing_carrier_preserves_configuration_and_blank_credentials():
    serializer = ShippingProviderSerializer(
        data={
            "name": "DHL",
            "code": "dhl-existing",
            "adapter_code": "dhl_express_native",
            "credentials": {
                "username": "test-user",
                "password": "test-secret",
                "account_number": "123456",
            },
            "configuration": {"request_pickup": True, "sandbox": True},
        }
    )
    assert serializer.is_valid(), serializer.errors
    provider = serializer.save()
    update = ShippingProviderSerializer(
        provider,
        data={
            "name": "Updated DHL",
            "code": "DHL-EXISTING",
            "credentials": {},
            "settings": {"product_code": "P"},
        },
        partial=True,
    )
    assert update.is_valid(), update.errors
    update.save()
    assert provider.configuration == {
        "request_pickup": True,
        "sandbox": True,
        "product_code": "P",
    }
    assert stored(provider)["password"] == "test-secret"
    assert provider.code == "dhl-existing"


@pytest.mark.django_db
def test_exact_carrier_lookup_finds_case_insensitive_code_for_editing():
    provider = ShippingProvider.objects.create(
        name="DHL", code="dhl-express-native", adapter_code="dhl_express_native"
    )
    ShippingProvider.objects.create(
        name="Other DHL",
        code="dhl-express-native-extra",
        adapter_code="dhl_express_native",
    )
    admin = User.objects.create_user(
        email="lookup-admin@example.com",
        password="synthetic-password",
        is_staff=True,
        is_superuser=True,
    )
    client = APIClient()
    client.force_authenticate(admin)
    response = client.get(
        "/api/v1/admin/shipping/providers/", {"code": "DHL-EXPRESS-NATIVE"}
    )
    assert response.status_code == 200
    rows = response.json()["data"]["results"]
    assert len(rows) == 1 and rows[0]["id"] == str(provider.pk)
