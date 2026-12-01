from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.orders.tests.factories import build_order_setup
from apps.shipping.models import (
    Shipment,
    ShippingAccount,
    ShippingMethod,
    ShippingProvider,
    ShippingRate,
    ShippingZone,
)
from apps.shipping.providers.base import ShippingProviderError
from apps.shipping.serializers import ShippingProviderSerializer
from apps.shipping.services.accounts import bind_account
from apps.shipping.services.packages import customs_for_items
from apps.shipping.tests.test_shipment_flow import (
    pack_and_ship,
    shipping_webhook,
)
from apps.shipping.tests.test_shipment_flow import (
    shipment_setup as _shipment_setup,
)

pytestmark = pytest.mark.django_db
shipment_setup = _shipment_setup


@pytest.fixture
def setup():
    return build_order_setup()


def account_for(seller, provider, **kwargs):
    return ShippingAccount.objects.create(
        seller=seller,
        provider=provider,
        name="Store account",
        credential_env_var=f"SHIPPING_STORE_{seller.id.hex.upper()}_TOKEN",
        **kwargs,
    )


def quote(setup, **kwargs):
    return setup["client"].post(
        "/api/v1/checkout/quotes/",
        {"address": str(setup["address"].id), "payment_method": "cod", **kwargs},
        format="json",
    )


def test_store_accounts_cannot_borrow_credentials_and_never_return_references(
    setup, monkeypatch
):
    first, other = setup["sellers"]
    provider = ShippingProvider.objects.get(code="order-manual")
    account = account_for(first, provider)
    assert (
        bind_account(provider, first.id).credential_env_var
        == account.credential_env_var
    )
    with pytest.raises(ShippingProviderError):
        bind_account(provider, other.id)
    with pytest.raises(ValidationError):
        ShippingAccount.objects.create(
            seller=other,
            provider=provider,
            name="Wrong store",
            credential_env_var=account.credential_env_var,
        )
    client = APIClient()
    client.force_authenticate(first)
    result = client.get("/api/v1/shipping/store/accounts/")
    assert result.status_code == 200
    assert result.json()["data"]["count"] == 1
    assert "credential_env_var" not in result.json()["data"]["results"][0]
    client.force_authenticate(other)
    assert (
        client.get(f"/api/v1/shipping/store/accounts/{account.id}/").status_code == 404
    )
    assert (
        client.patch(
            f"/api/v1/shipping/store/accounts/{account.id}/",
            {"is_active": False},
            format="json",
        ).status_code
        == 404
    )
    data = ShippingProviderSerializer(provider).data
    assert not {
        "configuration",
        "credential_env_var",
        "webhook_secret_env_var",
    }.intersection(data)


def test_store_cannot_modify_another_stores_zone_or_attach_method(setup):
    first, other = setup["sellers"]
    zone = ShippingZone.objects.create(seller=first, name="India", countries=["IN"])
    client = APIClient()
    client.force_authenticate(other)
    provider = ShippingProvider.objects.get(code="order-manual")
    assert (
        client.patch(
            f"/api/v1/shipping/store/zones/{zone.id}/",
            {"countries": ["AU"]},
            format="json",
        ).status_code
        == 404
    )
    response = client.post(
        "/api/v1/shipping/store/methods/",
        {
            "seller": str(first.id),
            "zone": str(zone.id),
            "provider": str(provider.id),
            "name": "Borrowed",
            "kind": "free",
            "currency": "INR",
        },
        format="json",
    )
    assert response.status_code == 400
    assert not ShippingMethod.objects.exists()


def test_checkout_compares_free_flat_and_live_and_recalculates_buyer_selection(setup):
    seller = setup["sellers"][0]
    provider = ShippingProvider.objects.get(code="order-manual")
    zone = ShippingZone.objects.create(seller=seller, name="India", countries=["IN"])
    ShippingMethod.objects.create(
        seller=seller,
        provider=provider,
        zone=zone,
        name="Live",
        kind="live",
        priority=1,
    )
    free = ShippingMethod.objects.create(
        seller=seller,
        provider=provider,
        zone=zone,
        name="Free over 150",
        kind="free",
        minimum_order=150,
    )
    flat = ShippingMethod.objects.create(
        seller=seller, provider=provider, zone=zone, name="Flat", kind="flat"
    )
    ShippingRate.objects.create(
        method=flat, amount=7, minimum_weight=0, maximum_weight=10
    )
    response = quote(setup)
    assert response.status_code == 201, response.json()
    group = next(
        g
        for g in response.json()["data"]["seller_quotes"]
        if g["seller"] == str(seller.id)
    )
    assert {row["rate"] for row in group["shipping_options"]} == {
        "0.00",
        "7.00",
        "20.00",
    }
    selected = quote(setup, shipping_choices={str(seller.id): str(free.id)})
    assert selected.status_code == 201
    assert selected.json()["data"]["shipping_total"] == "15.00"
    forged = quote(setup, shipping_choices={str(seller.id): "free-for-me"})
    assert forged.status_code == 400
    zone.countries = ["AU"]
    zone.save()
    assert quote(setup).status_code == 400


def test_checkout_rejects_foreign_currency_and_missing_customs(setup):
    provider = ShippingProvider.objects.get(code="order-manual")
    provider.configuration["currency"] = "USD"
    provider.save()
    assert quote(setup).status_code == 400
    setup["address"].country_code = "AU"
    setup["address"].save()
    response = quote(setup)
    assert response.status_code == 400
    assert "customs" in str(response.json()).lower()


def test_customer_cannot_configure_shipping_or_read_other_label(setup):
    client = setup["client"]
    assert (
        client.post(
            "/api/v1/shipping/store/zones/",
            {"name": "Invalid", "countries": ["IN"]},
            format="json",
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/shipping/labels/00000000-0000-0000-0000-000000000000/download.pdf/"
        ).status_code
        == 404
    )


def test_store_account_configuration_and_rate_foreign_keys_are_validated(setup):
    seller = setup["sellers"][0]
    client = APIClient()
    client.force_authenticate(seller)
    provider = ShippingProvider.objects.get(code="order-manual")
    reference = f"SHIPPING_STORE_{seller.id.hex.upper()}_TOKEN"
    created = client.post(
        "/api/v1/shipping/store/accounts/",
        {
            "provider": str(provider.id),
            "name": "Store carrier",
            "credential_env_var": reference,
        },
        format="json",
    )
    assert created.status_code == 201, created.json()
    assert reference not in str(created.json())
    assert created.json()["data"]["seller"] == str(seller.id)
    invalid = client.post(
        "/api/v1/shipping/store/rates/",
        {"method": "not-a-uuid", "amount": "1"},
        format="json",
    )
    assert invalid.status_code == 400


def test_customs_preserves_tariff_origin_currency_and_terms():
    item = {
        "name": "Shirt",
        "quantity": "2",
        "unit_price": "100",
        "weight": "1",
        "hs_code": "610910",
        "country_of_origin": "IN",
    }
    declaration = customs_for_items(
        [item], {"country_code": "IN"}, {"country_code": "AU"}, "INR"
    )
    assert declaration["incoterm"] == "DAP"
    assert declaration["items"][0]["hs_code"] == "610910"
    with pytest.raises(ShippingProviderError):
        customs_for_items(
            [{**item, "hs_code": ""}], {"country_code": "IN"}, {"country_code": "AU"}
        )


def test_shipment_keeps_full_address_package_items_and_private_label(shipment_setup):
    from apps.shipping.services.shipments import _shipment_inputs

    seller_order = shipment_setup["seller_orders"][0]
    item = seller_order.items.first()
    item.variant_snapshot.update({"length": "10", "width": "8", "height": "5"})
    item.save()
    rate_request, items = _shipment_inputs(seller_order)
    assert rate_request.destination["address_line_1"] == "1 Destination Road"
    assert rate_request.destination["recipient_name"] == "Order Customer"
    assert rate_request.height == Decimal("5") * item.quantity
    response = pack_and_ship(shipment_setup)
    assert response.status_code == 201, response.json()
    shipment = Shipment.objects.get(pk=response.json()["data"]["id"])
    assert shipment.shipment_items.get().quantity == item.quantity
    assert bytes(shipment.labels.get().content).startswith(b"%PDF-")
    url = response.json()["data"]["label_url"].replace("/api/backend/", "/api/v1/")
    assert shipment_setup["client"].get(url).status_code == 200
    other = APIClient()
    other.force_authenticate(
        next(s for s in shipment_setup["sellers"] if s.id != seller_order.seller_id)
    )
    assert other.get(url).status_code == 404


def test_account_webhook_verifies_own_secret_and_scopes_duplicate_ids(
    shipment_setup, monkeypatch
):
    for index, seller in enumerate(shipment_setup["sellers"]):
        secret_ref = f"SHIPPING_STORE_{seller.id.hex.upper()}_WEBHOOK"
        account_for(
            seller, shipment_setup["provider"], webhook_secret_env_var=secret_ref
        )
        monkeypatch.setenv(secret_ref, f"store-{index}-secret")
    shipments = []
    for index in range(2):
        response = pack_and_ship(shipment_setup, index)
        assert response.status_code == 201, response.json()
        shipments.append(Shipment.objects.get(pk=response.json()["data"]["id"]))
    for index, shipment in enumerate(shipments):
        owner_index = next(
            i
            for i, seller in enumerate(shipment_setup["sellers"])
            if seller.id == shipment.seller_order.seller_id
        )
        payload = {
            "event": "tracking.updated",
            "shipment": {
                "provider_shipment_id": shipment.provider_shipment_id,
                "status": "delivered",
            },
        }
        if index == 0:
            wrong = shipping_webhook(
                shipment_setup["client"],
                shipment.provider,
                payload,
                "same-event",
                secret=f"store-{1 - owner_index}-secret",
            )
            assert wrong.status_code == 403
        result = shipping_webhook(
            shipment_setup["client"],
            shipment.provider,
            payload,
            "same-event",
            secret=f"store-{owner_index}-secret",
        )
        assert result.status_code == 200, result.json()
        shipment.refresh_from_db()
        assert shipment.status == "out_for_delivery"
        assert shipment.delivery_verified_at is None
