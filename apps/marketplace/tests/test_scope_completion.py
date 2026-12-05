import io
import json
import time
from types import SimpleNamespace

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.carts.services.pricing import active_promotions
from apps.marketplace.bot_protection import verify_bot
from apps.marketplace.models import (
    BusinessSettings,
    IntegrationSettings,
    SocialIdentity,
)
from apps.marketplace.social_providers import consume_state, finish_login, start_login
from apps.orders.tests.factories import build_order_setup
from apps.promotions.models import Promotion

pytestmark = pytest.mark.django_db


def test_apple_validates_server_token_signature_and_nonce(monkeypatch):
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, rsa

    from apps.marketplace import social_providers
    from apps.marketplace.models import OAuthState

    private = ec.generate_private_key(ec.SECP256R1())
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    monkeypatch.setenv("APPLE_CLIENT_ID", "com.example.store")
    monkeypatch.setenv("APPLE_TEAM_ID", "TEAMID")
    monkeypatch.setenv("APPLE_KEY_ID", "KEYID")
    monkeypatch.setenv("APPLE_PRIVATE_KEY", pem)
    IntegrationSettings.objects.create(
        pk=1,
        apple_login_enabled=True,
        apple_redirect_uri="https://shop.example/api/auth/apple/callback",
    )
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        social_providers.apple_keys,
        "get_signing_key_from_jwt",
        lambda token: SimpleNamespace(key=signing_key.public_key()),
    )
    started = start_login("apple")
    pending = OAuthState.objects.get(provider="apple")
    claims = {
        "iss": "https://appleid.apple.com",
        "aud": "com.example.store",
        "sub": "apple-subject",
        "iat": int(time.time()),
        "exp": int(time.time()) + 300,
        "nonce": pending.nonce,
        "email": "apple-buyer@example.com",
        "email_verified": "true",
    }

    def exchange(url, data=None, headers=None):
        client_claims = jwt.decode(
            data["client_secret"],
            private.public_key(),
            algorithms=["ES256"],
            audience="https://appleid.apple.com",
        )
        assert client_claims["iss"] == "TEAMID"
        assert client_claims["sub"] == "com.example.store"
        return {"id_token": jwt.encode(claims, signing_key, algorithm="RS256")}

    monkeypatch.setattr(social_providers, "remote_json", exchange)
    tokens = finish_login(
        "apple",
        code="authorization",
        state=started["state"],
        browser_state=started["state"],
    )
    assert tokens["access"]
    started = start_login("apple")
    claims["nonce"] = "replayed-nonce"
    with pytest.raises(ValidationError):
        finish_login(
            "apple",
            code="authorization",
            state=started["state"],
            browser_state=started["state"],
        )


def as_user(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def test_facebook_state_is_one_use_and_cross_provider_state_is_rejected(monkeypatch):
    IntegrationSettings.objects.create(
        pk=1,
        facebook_login_enabled=True,
        facebook_redirect_uri="https://shop.example/api/auth/facebook/callback",
    )
    monkeypatch.setenv("FACEBOOK_CLIENT_ID", "facebook-app")
    monkeypatch.setenv("FACEBOOK_CLIENT_SECRET", "server-secret")
    started = start_login("facebook")
    with pytest.raises(ValidationError):
        consume_state("apple", started["state"], started["state"])

    def remote(url, data=None, headers=None):
        if "access_token" in url:
            return {"access_token": "provider-token"}
        if "debug_token" in url:
            return {
                "data": {
                    "is_valid": True,
                    "app_id": "facebook-app",
                    "user_id": "subject-1",
                    "expires_at": int(time.time()) + 1000,
                }
            }
        return {
            "id": "subject-1",
            "email": "new-facebook@example.com",
            "first_name": "Buyer",
        }

    monkeypatch.setattr("apps.marketplace.social_providers.remote_json", remote)
    tokens = finish_login(
        "facebook",
        code="authorization",
        state=started["state"],
        browser_state=started["state"],
    )
    assert tokens["access"]
    assert SocialIdentity.objects.filter(
        provider="facebook", subject="subject-1"
    ).exists()
    with pytest.raises(ValidationError):
        finish_login(
            "facebook",
            code="authorization",
            state=started["state"],
            browser_state=started["state"],
        )


def test_bot_check_is_enforced_on_backend_and_checks_score_hostname_action(monkeypatch):
    IntegrationSettings.objects.create(
        pk=1,
        recaptcha_enabled=True,
        recaptcha_site_key="public",
        recaptcha_hostname="shop.example",
    )
    monkeypatch.setenv("RECAPTCHA_SECRET_KEY", "private-key")
    response = APIClient().post(
        "/api/v1/auth/login/",
        {"email": "user@example.com", "password": "password"},
        format="json",
    )
    assert response.status_code == 400
    result = {
        "success": True,
        "score": 0.9,
        "hostname": "shop.example",
        "action": "login",
        "challenge_ts": timezone.now().isoformat(),
    }
    monkeypatch.setattr(
        "apps.marketplace.bot_protection.urlopen",
        lambda *args, **kwargs: io.BytesIO(json.dumps(result).encode()),
    )
    request = SimpleNamespace(headers={"X-Bot-Token": "token"})
    verify_bot(request, "login")
    for key, value in (
        ("score", 0.1),
        ("hostname", "evil.example"),
        ("action", "register"),
    ):
        previous = result[key]
        result[key] = value
        with pytest.raises(ValidationError):
            verify_bot(request, "login")
        result[key] = previous


def test_seller_clearance_needs_approval_and_cannot_discount_another_store():
    data = build_order_setup()
    BusinessSettings.objects.update_or_create(
        pk=1, defaults={"clearance_enabled": True}
    )
    seller = as_user(data["sellers"][0])
    url = "/api/v1/seller/marketplace/clearance/"
    body = {
        "name": "Season end",
        "products": [str(data["variants"][1].product_id)],
        "discount_type": "percentage",
        "value": "20",
        "is_active": True,
    }
    assert seller.post(url, body, format="json").status_code == 400
    body["products"] = [str(data["variants"][0].product_id)]
    created = seller.post(url, body, format="json")
    assert created.status_code == 201, created.data
    offer = Promotion.objects.get(pk=created.data["data"]["id"])
    assert offer.scope == "product" and offer.owner_id == data["sellers"][0].id
    assert not active_promotions().filter(pk=offer.pk).exists()
    admin = as_user(
        User.objects.create_superuser(
            email="scope-admin@example.com", password="test-password"
        )
    )
    approved = admin.post(
        f"/api/v1/admin/marketplace/promotions/{offer.id}/approve/", {}, format="json"
    )
    assert approved.status_code == 200, approved.data
    assert active_promotions().filter(pk=offer.pk).exists()
    offers = APIClient().get("/api/v1/marketplace/offers/", {"kind": "clearance"})
    assert offers.status_code == 200, offers.data
    assert len(offers.data["data"][0]["products"]) == 1
    updated = seller.patch(url + str(offer.id) + "/", {"value": "30"}, format="json")
    assert updated.status_code == 200, updated.data
    assert not active_promotions().filter(pk=offer.pk).exists()


def test_page_seo_is_admin_controlled_and_rejects_private_paths():
    admin = as_user(
        User.objects.create_superuser(
            email="seo-admin@example.com", password="test-password"
        )
    )
    url = "/api/v1/admin/marketplace/seo/"
    assert (
        admin.post(
            url, {"path": "/account", "title": "Private"}, format="json"
        ).status_code
        == 400
    )
    created = admin.post(
        url,
        {"path": "/faq/", "title": "Store answers", "index": False, "max_snippet": 80},
        format="json",
    )
    assert created.status_code == 201, created.data
    assert admin.post(url, {"path": "/faq/"}, format="json").status_code == 400
    public = APIClient().get("/api/v1/marketplace/seo/", {"path": "/faq"})
    assert public.data["data"]["index"] is False
    assert public.data["data"]["max_snippet"] == 80
