import json
import uuid
from datetime import timedelta
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from django.urls import include, path
from rest_framework.test import APIClient

from apps.licensing.crypto import (
    decrypt_purchase_code,
    issue_license_token,
    verify_license_token,
)
from apps.licensing.exceptions import LicenseTokenError
from apps.licensing.models import (
    LicenseActivation,
    LicenseAuditEvent,
    LicenseProduct,
    LicensePurchase,
    LicenseRelease,
)
from apps.licensing.providers import VerifiedSale

pytestmark = pytest.mark.django_db

PURCHASE_CODE = "11111111-2222-3333-4444-555555555555"

# Isolated author-service harness; these routes are never mounted by config.urls.
urlpatterns = [path("api/v1/licences/", include("apps.licensing.urls"))]


@pytest.fixture(autouse=True)
def isolated_author_service(settings):
    settings.ROOT_URLCONF = __name__
    settings.MIDDLEWARE = [
        middleware for middleware in settings.MIDDLEWARE
        if middleware != "apps.installation.enforcement.LicenceEnforcementMiddleware"
    ]


class StubVerifier:
    def __init__(self, *, item_id=987654):
        self.item_id = item_id

    def verify(self, purchase_code):
        assert purchase_code == PURCHASE_CODE
        return VerifiedSale(
            item_id=self.item_id,
            buyer_username="market-buyer",
            license_type="Regular License",
            purchased_at=timezone.now() - timedelta(days=30),
            supported_until=timezone.now() + timedelta(days=180),
        )


@pytest.fixture(autouse=True)
def license_keys(settings):
    cache.clear()
    private_key = Ed25519PrivateKey.generate()
    settings.LICENSE_ED25519_PRIVATE_KEY = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    settings.LICENSE_ED25519_PUBLIC_KEY = (
        private_key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    settings.LICENSE_PURCHASE_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.LICENSE_GRACE_PERIOD_SECONDS = 7 * 24 * 60 * 60
    settings.LICENSE_VALIDATION_INTERVAL_SECONDS = 24 * 60 * 60
    settings.LICENSE_UPDATE_URL_TTL_SECONDS = 300


@pytest.fixture
def product():
    return LicenseProduct.objects.create(
        code="animorax",
        name="AnimoraX",
        envato_item_id=987654,
        current_version="1.2.0",
        maximum_production_activations=2,
    )


@pytest.fixture
def client():
    return APIClient()


def activation_payload(
    *,
    domain="shop.example.com",
    installation_id=None,
    environment="production",
):
    return {
        "product_code": "animorax",
        "purchase_code": PURCHASE_CODE,
        "customer_email": "owner@example.com",
        "domain": domain,
        "installation_id": str(installation_id or uuid.uuid4()),
        "app_version": "1.0.0",
        "environment": environment,
    }


def post_activation(client, payload):
    with patch(
        "apps.licensing.services.get_sale_verifier",
        return_value=StubVerifier(),
    ):
        return client.post(
            "/api/v1/licences/activate/",
            payload,
            format="json",
        )


def test_activation_encrypts_purchase_code_and_is_idempotent(client, product):
    installation_id = uuid.uuid4()
    payload = activation_payload(installation_id=installation_id)
    first = post_activation(client, payload)
    repeated = post_activation(client, payload)

    assert first.status_code == 201, first.json()
    assert repeated.status_code == 200, repeated.json()
    assert LicenseActivation.objects.count() == 1
    purchase = LicensePurchase.objects.get()
    assert purchase.encrypted_purchase_code != PURCHASE_CODE
    assert decrypt_purchase_code(purchase.encrypted_purchase_code) == PURCHASE_CODE
    assert PURCHASE_CODE not in json.dumps(
        list(LicenseAuditEvent.objects.values()), default=str
    )
    claims = verify_license_token(
        repeated.json()["data"]["token"],
        domain="shop.example.com",
        installation_id=installation_id,
    )
    assert claims["product"] == "animorax"
    assert claims["validation_mode"] == "online"


def test_configured_production_limit_and_staging_binding(client, product):
    first = post_activation(
        client,
        activation_payload(domain="one.example.com", installation_id=uuid.uuid4()),
    )
    second = post_activation(
        client,
        activation_payload(domain="two.example.com", installation_id=uuid.uuid4()),
    )
    third = post_activation(
        client,
        activation_payload(domain="three.example.com", installation_id=uuid.uuid4()),
    )
    staging = post_activation(
        client,
        activation_payload(
            domain="staging.one.example.com",
            installation_id=uuid.uuid4(),
            environment="staging",
        ),
    )
    unrelated_staging = post_activation(
        client,
        activation_payload(
            domain="staging.unrelated.example",
            installation_id=uuid.uuid4(),
            environment="staging",
        ),
    )

    assert first.status_code == 201, first.json()
    assert second.status_code == 201, second.json()
    assert third.status_code == 400, third.json()
    assert staging.status_code == 201, staging.json()
    assert unrelated_staging.status_code == 400, unrelated_staging.json()
    assert (
        LicenseActivation.objects.filter(
            environment="production", status="active"
        ).count()
        == 2
    )


def test_validation_rotation_deactivation_and_grace(client, product):
    installation_id = uuid.uuid4()
    activated = post_activation(
        client, activation_payload(installation_id=installation_id)
    )
    token = activated.json()["data"]["token"]
    validated = client.post(
        "/api/v1/licences/validate/",
        {
            "token": token,
            "domain": "shop.example.com",
            "installation_id": str(installation_id),
            "app_version": "1.1.0",
        },
        format="json",
    )
    assert validated.status_code == 200, validated.json()
    refreshed = validated.json()["data"]["token"]
    stale = client.post(
        "/api/v1/licences/validate/",
        {
            "token": token,
            "domain": "shop.example.com",
            "installation_id": str(installation_id),
            "app_version": "1.1.0",
        },
        format="json",
    )
    assert stale.status_code == 400
    deactivated = client.post(
        "/api/v1/licences/deactivate/",
        {
            "token": refreshed,
            "domain": "shop.example.com",
            "installation_id": str(installation_id),
        },
        format="json",
    )
    assert deactivated.status_code == 200, deactivated.json()
    assert LicenseActivation.objects.get().status == "deactivated"

    activation = LicenseActivation.objects.get()
    activation.status = "active"
    activation.last_validated_at = timezone.now() - timedelta(days=2)
    activation.grace_expires_at = timezone.now() + timedelta(days=2)
    activation.token_id = uuid.uuid4()
    activation.save()
    grace_token = issue_license_token(activation)
    claims = verify_license_token(
        grace_token,
        domain=activation.domain,
        installation_id=activation.installation_id,
    )
    assert claims["validation_mode"] == "grace"
    with pytest.raises(LicenseTokenError):
        verify_license_token(
            grace_token,
            now=timezone.now() + timedelta(days=3),
        )


def test_transfer_and_release_entitlement(client, product):
    installation_id = uuid.uuid4()
    activated = post_activation(
        client, activation_payload(installation_id=installation_id)
    )
    new_installation_id = uuid.uuid4()
    transfer = client.post(
        "/api/v1/licences/transfer/",
        {
            "token": activated.json()["data"]["token"],
            "domain": "shop.example.com",
            "installation_id": str(installation_id),
            "new_domain": "new-shop.example.com",
            "new_installation_id": str(new_installation_id),
            "app_version": "1.1.0",
        },
        format="json",
    )
    assert transfer.status_code == 200, transfer.json()
    assert LicenseActivation.objects.filter(status="transferred").count() == 1
    assert LicenseActivation.objects.filter(status="active").count() == 1

    release = LicenseRelease.objects.create(
        product=product,
        version="1.2.0",
        download_url="https://downloads.example.com/animorax-1.2.0.zip",
        sha256="a" * 64,
        release_notes="Security and reliability update.",
        requires_active_support=True,
        published_at=timezone.now(),
    )
    check = client.post(
        "/api/v1/licences/releases/check/",
        {
            "token": transfer.json()["data"]["token"],
            "domain": "new-shop.example.com",
            "installation_id": str(new_installation_id),
            "current_version": "1.0.0",
        },
        format="json",
    )
    assert check.status_code == 200, check.json()
    assert check.json()["data"]["update_available"] is True
    assert check.json()["data"]["sha256"] == release.sha256
    download = client.get(check.json()["data"]["download_url"])
    assert download.status_code == 302
    assert download["Location"] == release.download_url
    download_url = check.json()["data"]["download_url"]
    tampered = client.get(download_url[:-2] + "x/")
    assert tampered.status_code == 400


def test_wrong_item_domain_and_token_tampering_are_rejected(client, product):
    payload = activation_payload(domain="https://shop.example.com/path")
    invalid_domain = post_activation(client, payload)
    assert invalid_domain.status_code == 400

    with patch(
        "apps.licensing.services.get_sale_verifier",
        return_value=StubVerifier(item_id=123),
    ):
        wrong_item = client.post(
            "/api/v1/licences/activate/",
            activation_payload(),
            format="json",
        )
    assert wrong_item.status_code == 400
    assert LicenseAuditEvent.objects.filter(action="reject").count() == 2
    assert PURCHASE_CODE not in json.dumps(
        list(LicenseAuditEvent.objects.values()), default=str
    )

    valid = post_activation(client, activation_payload())
    body = valid.json()["data"]
    tampered = client.post(
        "/api/v1/licences/validate/",
        {
            "token": body["token"][:-1] + "x",
            "domain": body["domain"],
            "installation_id": str(LicenseActivation.objects.get().installation_id),
            "app_version": "1.0.1",
        },
        format="json",
    )
    assert tampered.status_code == 400


def test_release_model_rejects_insecure_download_url(product):
    with pytest.raises(DjangoValidationError, match="HTTPS"):
        LicenseRelease.objects.create(
            product=product,
            version="1.3.0",
            download_url="http://downloads.example.com/update.zip",
            sha256="b" * 64,
            published_at=timezone.now(),
        )


def test_purchase_code_case_cannot_bypass_activation_limit(client, product):
    product.maximum_production_activations = 1
    product.save(update_fields=("maximum_production_activations",))
    first = post_activation(client, activation_payload())
    upper = post_activation(
        client,
        {
            **activation_payload(domain="second-shop.example.com"),
            "purchase_code": PURCHASE_CODE.upper(),
        },
    )

    assert first.status_code == 201
    assert upper.status_code == 400
    assert LicensePurchase.objects.count() == 1


def test_malformed_purchase_code_is_rejected_before_envato(client, product):
    with patch("apps.licensing.services.get_sale_verifier") as verifier:
        response = client.post(
            "/api/v1/licences/activate/",
            {**activation_payload(), "purchase_code": "not-a-code"},
            format="json",
        )

    assert response.status_code == 400
    verifier.assert_not_called()


def test_release_check_picks_up_support_renewed_after_activation(
    client, product, settings
):
    settings.LICENSE_SUPPORT_REFRESH_SECONDS = 0
    installation_id = uuid.uuid4()
    token = post_activation(
        client, activation_payload(installation_id=installation_id)
    ).json()["data"]["token"]
    purchase = LicensePurchase.objects.get()
    purchase.supported_until = timezone.now() - timedelta(days=10)
    purchase.save(update_fields=("supported_until",))
    LicenseRelease.objects.create(
        product=product,
        version="1.3.0",
        download_url="https://downloads.example.com/animorax-1.3.0.zip",
        sha256="b" * 64,
        requires_active_support=True,
        published_at=timezone.now() - timedelta(days=1),
    )
    body = {
        "token": token,
        "domain": "shop.example.com",
        "installation_id": str(installation_id),
        "current_version": "1.2.0",
    }

    with patch(
        "apps.licensing.services.get_sale_verifier",
        return_value=StubVerifier(),
    ):
        renewed = client.post("/api/v1/licences/releases/check/", body, format="json")

    assert renewed.status_code == 200, renewed.json()
    assert renewed.json()["data"]["update_available"] is True
    purchase.refresh_from_db()
    assert purchase.supported_until > timezone.now()
