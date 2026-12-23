from datetime import timedelta
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.urls import Resolver404, resolve
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE, CUSTOMER_ROLE
from apps.installation import client as licence_client
from apps.installation import services
from apps.installation.models import InstallationLicence
from apps.licensing.models import LicenseActivation, LicenseProduct, LicenseRelease
from apps.licensing.providers import VerifiedSale
from apps.licensing.views import (
    ActivateLicenseView, ValidateLicenseView, DeactivateLicenseView,
    TransferLicenseView, ReleaseCheckView,
)

pytestmark = pytest.mark.django_db

PURCHASE_CODE = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
ITEM_ID = 424242


class StubEnvato:
    def verify(self, purchase_code):
        if purchase_code != PURCHASE_CODE:
            from apps.licensing.exceptions import LicenseVerificationError

            raise LicenseVerificationError("The purchase code could not be verified.")
        return VerifiedSale(
            item_id=ITEM_ID,
            buyer_username="buyer",
            license_type="Regular License",
            purchased_at=timezone.now() - timedelta(days=3),
            supported_until=timezone.now() + timedelta(days=180),
        )


@pytest.fixture(autouse=True)
def author_server(settings):
    """Route the buyer client to the real author endpoints in-process."""
    cache.clear()
    key = Ed25519PrivateKey.generate()
    settings.LICENSE_ED25519_PRIVATE_KEY = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    settings.LICENSE_ED25519_PUBLIC_KEY = (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    settings.LICENSE_PURCHASE_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.LICENSE_SERVER_URL = "https://licence.example.com/api/v1/licences"
    settings.LICENSE_PRODUCT_CODE = "animorax"
    settings.APP_VERSION = "1.1.0"
    LicenseProduct.objects.create(
        code="animorax",
        name="AnimoraX",
        envato_item_id=ITEM_ID,
        current_version="1.1.0",
        maximum_production_activations=1,
    )
    author = APIRequestFactory()
    author_views = {
        "activate": ActivateLicenseView,
        "validate": ValidateLicenseView,
        "deactivate": DeactivateLicenseView,
        "transfer": TransferLicenseView,
        "releases/check": ReleaseCheckView,
    }
    state = {"down": False}

    def fake_call(endpoint, payload, *, timeout=None):
        if state["down"]:
            raise licence_client.LicenceServerUnavailable(
                "The licence server could not be reached."
            )
        # The author server is a separate deployment in production.
        # This legacy in-process Envato fixture predates platform selection.
        # Native platform/plan integration is covered in license-server/tests.
        payload = dict(payload)
        if endpoint.strip("/") == "activate":
            assert payload.pop("platform_code", "envato") == "envato"
        with (
            patch(
                "apps.licensing.services.get_sale_verifier", return_value=StubEnvato()
            ),
            patch("apps.licensing.views.reverse", side_effect=lambda name, kwargs:
                  "/api/v1/licences/releases/download/" + kwargs["signed"] + "/"),
        ):
            request = author.post(
                f"/api/v1/licences/{endpoint.strip('/')}/", payload, format="json"
            )
            response = author_views[endpoint.strip('/')].as_view()(request)
        body = response.data
        if response.status_code >= 400:
            raise licence_client.LicenceServerError(licence_client._error_message(body))
        return body["data"]

    with patch.object(licence_client, "call", side_effect=fake_call):
        yield state


def activate(domain="shop.example.com"):
    return services.activate(
        purchase_code=PURCHASE_CODE.upper() + "  ",
        customer_email="owner@example.com",
        domain=domain,
        environment="production",
    )


def test_new_installation_is_not_activated_and_store_unaffected():
    status = services.licence_status()
    assert status["status"] == services.STATUS_NOT_ACTIVATED
    assert status["is_activated"] is False
    assert APIClient().get("/api/v1/health/").status_code == 200


def test_activation_stores_verified_token_but_never_the_purchase_code():
    licence = activate("Shop.Example.com.")
    status = services.licence_status(licence)

    assert status["status"] == services.STATUS_ACTIVE
    assert status["domain"] == "shop.example.com"
    assert status["purchase_code_hint"] == "eeee"
    assert status["support_until"] is not None
    stored = InstallationLicence.objects.values().get()
    assert PURCHASE_CODE not in str(stored).lower()
    assert LicenseActivation.objects.get().installation_id == licence.installation_id


def test_wrong_purchase_code_is_reported_without_activating():
    expected = licence_client.LicenceServerError
    with pytest.raises(expected, match="could not be verified"):
        services.activate(
            purchase_code="00000000-0000-4000-8000-000000000000",
            customer_email="owner@example.com",
            domain="shop.example.com",
            environment="production",
        )
    assert services.licence_status()["status"] == services.STATUS_NOT_ACTIVATED


def test_refresh_rotates_token_and_survives_server_outage(author_server):
    licence = activate()
    first_token = licence.token
    licence = services.refresh(force=True)
    assert licence.token != first_token
    assert licence.last_error == ""

    author_server["down"] = True
    licence = services.refresh(force=True)
    status = services.licence_status(licence)
    assert status["status"] == services.STATUS_ACTIVE
    assert "could not be reached" in status["last_error"]


def test_update_notice_and_signed_download_link():
    activate()
    LicenseRelease.objects.create(
        product=LicenseProduct.objects.get(),
        version="1.2.0",
        download_url="https://downloads.example.com/animorax-1.2.0.zip",
        sha256="c" * 64,
        release_notes="Faster checkout.",
        requires_active_support=True,
        published_at=timezone.now() - timedelta(hours=1),
    )
    licence = services.refresh(force=True)
    status = services.licence_status(licence)
    assert status["update_available"] is True
    assert status["latest_version"] == "1.2.0"
    assert status["release_notes"] == "Faster checkout."
    link = services.update_download_link()
    assert "/releases/download/" in link["download_url"]


def test_deactivate_releases_the_activation_slot():
    activate()
    services.deactivate()
    assert services.licence_status()["status"] == services.STATUS_NOT_ACTIVATED
    deactivated = LicenseActivation.Status.DEACTIVATED
    assert LicenseActivation.objects.get().status == deactivated
    # The single production slot is free again for a new domain.
    activate("new-shop.example.com")
    assert services.licence_status()["status"] == services.STATUS_ACTIVE


def test_licence_api_is_admin_only_and_validates_input():
    password = "Strong-pass-123!"
    customer = User.objects.create_user(email="c@example.com", password=password)
    customer.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    admin = User.objects.create_user(email="a@example.com", password=password)
    admin.groups.add(Group.objects.get(name=ADMIN_ROLE))
    anonymous, customer_client, admin_client = APIClient(), APIClient(), APIClient()
    customer_client.force_authenticate(customer)
    admin_client.force_authenticate(admin)

    assert anonymous.get("/api/v1/admin/licence/").status_code == 401
    assert customer_client.get("/api/v1/admin/licence/").status_code == 403
    bad = admin_client.post(
        "/api/v1/admin/licence/activate/",
        {"purchase_code": "abc", "customer_email": "x@example.com", "domain": "a.com"},
        format="json",
    )
    assert bad.status_code == 400
    ok = admin_client.post(
        "/api/v1/admin/licence/activate/",
        {
            "purchase_code": PURCHASE_CODE,
            "customer_email": "owner@example.com",
            "domain": "shop.example.com",
        },
        format="json",
    )
    assert ok.status_code == 201, ok.json()
    assert ok.json()["data"]["status"] == services.STATUS_ACTIVE
    assert "token" not in ok.json()["data"]


def test_client_refuses_plain_http_licence_server(settings):
    settings.DEBUG = False
    settings.LICENSE_SERVER_URL = "http://licence.example.com/api/v1/licences"
    with pytest.raises(licence_client.LicenceServerUnavailable, match="HTTPS"):
        licence_client._base_url()


LOCKED_PATHS = (
    "/api/v1/products/",
    "/api/v1/storefront/homepage-sections/",
    "/api/v1/cart/",
    "/api/v1/orders/",
    "/api/v1/seller/products/",
    "/api/v1/admin/themes/",
)


@pytest.fixture
def buyer_install(settings):
    from apps.installation.enforcement import clear_licence_state_cache

    settings.LICENSE_SERVER_ROLE = "customer"
    clear_licence_state_cache()
    yield
    clear_licence_state_cache()


def test_unlicensed_install_locks_the_app_but_keeps_activation_reachable(
    buyer_install,
):
    anonymous = APIClient()
    for path in LOCKED_PATHS:
        response = anonymous.get(path)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "licence_required"
    assert anonymous.get("/api/v1/health/").status_code == 200
    state = anonymous.get("/api/v1/licence-state/").json()["data"]
    assert state == {"activated": False, "enforced": True}
    # Sign-in and the activation API stay reachable (auth decides access).
    assert anonymous.post("/api/v1/auth/login/", {}, format="json").status_code != 403
    assert anonymous.get("/api/v1/admin/licence/").status_code == 401


def test_verified_licence_unlocks_everything_without_restrictions(buyer_install):
    activate()
    anonymous = APIClient()
    assert anonymous.get("/api/v1/products/").status_code == 200
    assert anonymous.get("/api/v1/storefront/homepage-sections/").status_code == 200
    assert anonymous.get("/api/v1/licence-state/").json()["data"]["activated"] is True


def test_deactivation_locks_again_immediately(buyer_install):
    activate()
    assert APIClient().get("/api/v1/products/").status_code == 200
    services.deactivate()
    assert APIClient().get("/api/v1/products/").status_code == 403


def test_forged_token_does_not_unlock(buyer_install):
    licence = InstallationLicence.load()
    licence.domain = "shop.example.com"
    licence.token = "eyJhbGciOiJFZERTQSJ9.eyJmYWtlIjp0cnVlfQ.c2lnbmF0dXJl"
    licence.save()
    assert APIClient().get("/api/v1/products/").status_code == 403


def test_author_role_cannot_disable_customer_enforcement(settings):
    settings.LICENSE_SERVER_ROLE = "author"
    assert APIClient().get("/api/v1/products/").status_code == 403
    assert services.licence_status()["server_role"] == "customer"


@pytest.mark.parametrize("path", [
    "/api/v1/licences/activate/", "/api/v1/admin/licensing/products/",
])
def test_author_routes_are_not_mounted(settings, path):
    settings.LICENSE_SERVER_ROLE = "author"
    with pytest.raises(Resolver404):
        resolve(path)


def test_superuser_keeps_django_admin_for_data_recovery(buyer_install, client):
    password = "Strong-pass-123!"
    owner = User.objects.create_superuser(email="o@example.com", password=password)
    client.force_login(owner)
    assert client.get("/admin/").status_code == 200
    visitor = User.objects.create_user(email="v@example.com", password=password)
    client.force_login(visitor)
    assert client.get("/admin/").status_code == 403
