import base64
import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from apps.shipping.credentials import apply_credentials
from apps.shipping.providers.base import (
    ShipmentRequest,
    ShippingProviderError,
    ShippingRequest,
)
from apps.shipping.providers.canada_post import NativeCanadaPostAdapter
from apps.shipping.providers.delhivery import NativeDelhiveryAdapter
from apps.shipping.providers.royal_mail import NativeRoyalMailAdapter
from apps.shipping.providers.sendcloud import NativeSendcloudAdapter
from apps.shipping.providers.usps import NativeUSPSAdapter


class Journal:
    def __init__(self):
        self.data = {}

    def save(self, **data):
        self.data.update(data)


def setup(adapter, country, currency, credentials, configuration=None):
    provider = SimpleNamespace(
        pk="carrier-1",
        adapter_code=adapter,
        configuration=configuration or {},
        credential_env_var="",
        webhook_secret_env_var="",
        encrypted_credentials=b"",
    )
    provider.encrypted_credentials = apply_credentials(provider, adapter, credentials)
    seller = SimpleNamespace(email="synthetic@example.com", mobile_number="9999999999")
    warehouse = SimpleNamespace(
        name="Warehouse",
        seller=seller,
        seller_id="seller-1",
        country_code=country,
        address_line_1="10 Main Street",
        address_line_2="",
        city="City",
        state="CA" if country == "US" else "ON",
        postal_code="90210" if country == "US" else "K1A0B1",
    )
    destination = {
        "recipient_name": "Test Buyer",
        "mobile_number": "9999999999",
        "email": "synthetic@example.com",
        "address_line_1": "20 Road & Lane",
        "address_line_2": "",
        "city": "City",
        "state": warehouse.state,
        "postal_code": "110001" if country == "IN" else warehouse.postal_code,
        "country_code": country,
    }
    if country == "IN":
        warehouse.postal_code = "452001"
    package = {
        "weight": "1",
        "dimensions": {"length": "20", "width": "15", "height": "10"},
    }
    order = SimpleNamespace(
        order=SimpleNamespace(currency=currency),
        created_at=datetime(2026, 12, 24, tzinfo=UTC),
        merchandise_subtotal=Decimal("90"),
        discount_total=Decimal("0"),
        shipping_total=Decimal("10"),
    )
    request = ShipmentRequest(
        "5ad19138-a66a-4946-88e4-ad3838424640",
        order,
        warehouse,
        destination,
        ({"name": "Product & More", "quantity": "1", "sku": "SYNTHETIC"},),
        Decimal("100"),
        packages=(package,),
    )
    return provider, request, Journal()


def test_delhivery_direct_booking_rate_label_and_no_duplicate_after_label_failure():
    provider, request, journal = setup(
        "delhivery_native",
        "IN",
        "INR",
        {
            "api_token": "test-token",
            "client_name": "CaseSensitive",
            "pickup_location": "Main",
        },
        {"sandbox": True, "pickup_managed_in_one": True},
    )
    calls = []
    failed = [False]

    def transport(method, url, payload=None, headers=None, *, form=False):
        calls.append(url)
        assert url.startswith("https://staging-express.delhivery.com/")
        assert headers == {"Authorization": "Token test-token"}
        if "pin-codes" in url:
            return 200, {
                "delivery_codes": [
                    {"postal_code": {"pin": 110001, "pre_paid": "Y", "cod": "Y"}}
                ]
            }
        if "charges" in url:
            assert payload["pt"] == "Pre-paid"
            assert payload["cgm"] == "1000"
            return 200, [{"total_amount": 52.25}]
        if "create.json" in url:
            assert form and payload["format"] == "json"
            body = json.loads(payload["data"])
            assert body["shipments"][0]["add"] == "20 Road & Lane"
            assert body["pickup_location"]["name"] == "Main"
            return 200, {
                "success": True,
                "packages": [{"status": "Success", "waybill": "AWB-1"}],
            }
        if "packing_slip" in url:
            if not failed[0]:
                failed[0] = True
                raise ShippingProviderError("network_error")
            return 200, {"pdf_download_link": "https://labels.example.test/label.pdf"}
        raise AssertionError(url)

    adapter = NativeDelhiveryAdapter(transport, lambda *args: journal)
    rate = adapter.get_rate(
        provider, ShippingRequest(request.warehouse, request.destination, Decimal("1"))
    )
    assert rate.rate == Decimal("52.25")
    with pytest.raises(ShippingProviderError, match="network_error"):
        adapter.create_shipment(provider, request)
    assert journal.data["waybill"] == "AWB-1"
    assert adapter.create_shipment(provider, request).tracking_number == "AWB-1"
    assert sum("create.json" in url for url in calls) == 1


def test_delhivery_uncertain_post_requires_reconciliation_instead_of_recreating():
    provider, request, journal = setup(
        "delhivery_native",
        "IN",
        "INR",
        {"api_token": "token", "client_name": "Client", "pickup_location": "Main"},
        {"pickup_managed_in_one": True},
    )
    journal.save(creation_started=True)

    def transport(method, url, payload=None, headers=None, **kwargs):
        assert "create.json" not in url
        return (
            (
                200,
                {"delivery_codes": [{"postal_code": {"pin": 110001, "pre_paid": "Y"}}]},
            )
            if "pin-codes" in url
            else (200, {"ShipmentData": []})
        )

    with pytest.raises(ShippingProviderError, match="requires_reconciliation"):
        NativeDelhiveryAdapter(transport, lambda *args: journal).create_shipment(
            provider, request
        )


def test_delhivery_returned_delivery_is_not_customer_delivered():
    provider, _, _ = setup(
        "delhivery_native",
        "IN",
        "INR",
        {"api_token": "token", "client_name": "Client", "pickup_location": "Main"},
    )
    adapter = NativeDelhiveryAdapter(
        lambda *args, **kwargs: (
            200,
            {
                "ShipmentData": [
                    {
                        "Shipment": {
                            "AWB": "1",
                            "Status": {
                                "Status": "Delivered",
                                "StatusType": "RT",
                                "StatusDateTime": "2026-12-24T12:00:00",
                            },
                        }
                    }
                ]
            },
        )
    )
    result = adapter.track_shipment(provider, SimpleNamespace(tracking_number="1"))
    assert result.status == "delivery_failed"
    assert result.occurred_at.utcoffset().total_seconds() == 19800


def test_sendcloud_v3_quote_and_authenticated_label_download():
    provider, request, journal = setup(
        "sendcloud_native",
        "NL",
        "EUR",
        {"public_key": "public", "private_key": "private"},
        {"shipping_option_code": "postnl:standard"},
    )
    calls = []

    def transport(method, url, payload=None, headers=None):
        assert (
            headers["Authorization"]
            == "Basic " + base64.b64encode(b"public:private").decode()
        )
        calls.append((url, payload))
        if url.endswith("shipping-options"):
            assert payload["calculate_quotes"] is True
            return 200, {
                "data": [
                    {
                        "code": "postnl:standard",
                        "quotes": [
                            {"price": {"total": {"currency": "EUR", "value": "4.25"}}}
                        ],
                    }
                ]
            }
        assert url.endswith("/v3/shipments/announce")
        assert payload["external_reference_id"] == request.internal_shipment_id
        return 201, {
            "data": {
                "id": "shipment-1",
                "errors": [],
                "parcels": [
                    {
                        "id": 123,
                        "announced_at": "2026-12-24T10:00:00Z",
                        "status": {"code": "READY_TO_SEND"},
                        "tracking_number": "AWB-1",
                    }
                ],
            }
        }

    def label(url, headers):
        assert url == "https://panel.sendcloud.sc/api/v3/parcels/123/documents/label"
        assert headers["Authorization"].startswith("Basic ")
        return b"%PDF-synthetic-label"

    adapter = NativeSendcloudAdapter(transport, lambda *args: journal, label)
    assert adapter.get_rate(
        provider,
        ShippingRequest(
            request.warehouse,
            request.destination,
            Decimal("1"),
            Decimal("20"),
            Decimal("15"),
            Decimal("10"),
            currency="EUR",
        ),
    ).rate == Decimal("4.25")
    assert (
        adapter.create_shipment(provider, request).label_content
        == b"%PDF-synthetic-label"
    )


@pytest.mark.parametrize(
    "response",
    [
        {"data": {"errors": [{"code": "carrier_error"}], "id": "saved", "parcels": []}},
        {
            "data": {
                "id": "saved",
                "parcels": [{"status": {"code": "ANNOUNCEMENT_FAILED"}}],
            }
        },
    ],
)
def test_sendcloud_201_does_not_mean_carrier_accepted(response):
    provider, request, journal = setup(
        "sendcloud_native",
        "NL",
        "EUR",
        {"public_key": "public", "private_key": "private"},
        {"shipping_option_code": "postnl:standard"},
    )
    with pytest.raises(ShippingProviderError, match="announcement_failed"):
        NativeSendcloudAdapter(
            lambda *a: (201, response), lambda *a: journal
        ).create_shipment(provider, request)
    assert journal.data["shipment_id"] == "saved"


@pytest.mark.parametrize(
    "adapter,credentials",
    [
        (NativeSendcloudAdapter, {"public_key": "public", "private_key": "private"}),
        (
            NativeUSPSAdapter,
            {
                "client_id": "id",
                "client_secret": "secret",
                "crid": "123",
                "mid": "123",
                "eps_account_number": "123",
            },
        ),
    ],
)
def test_queued_cancellation_and_disputed_refund_are_not_confirmed(
    adapter, credentials
):
    code = "sendcloud_native" if adapter is NativeSendcloudAdapter else "usps_native"
    provider, _, _ = setup(code, "US", "USD", credentials)

    def transport(method, url, payload=None, headers=None):
        if "oauth2" in url:
            return 200, {"access_token": "token", "expires_in": 3600}
        if "payment-authorization" in url:
            return 200, {"paymentAuthorizationToken": "payment-token"}
        return 202, {"data": {"status": "queued"}, "status": "DISPUTED"}

    with pytest.raises(ShippingProviderError, match="pending_confirmation"):
        adapter(transport).cancel_shipment(
            provider,
            SimpleNamespace(tracking_number="AWB", provider_shipment_id="saved"),
        )


def test_usps_oauth_payment_headers_and_reprint_retry_never_rebuy():
    provider, request, journal = setup(
        "usps_native",
        "US",
        "USD",
        {
            "client_id": "test-id",
            "client_secret": "secret",
            "crid": "123456",
            "mid": "123456",
            "eps_account_number": "1001",
        },
        {"sandbox": True},
    )
    calls = []

    def transport(method, url, payload=None, headers=None):
        assert url.startswith("https://apis-tem.usps.com/")
        calls.append(url)
        if "oauth2" in url:
            assert payload["client_id"] == "test-id"
            return 200, {"access_token": "test-access", "expires_in": 300}
        assert headers["Authorization"] == "Bearer test-access"
        if "payment-authorization" in url:
            assert [r["roleName"] for r in payload["roles"]] == ["PAYER", "LABEL_OWNER"]
            return 200, {"paymentAuthorizationToken": "payment-token"}
        assert headers["X-Payment-Authorization-Token"] == "payment-token"
        assert headers["X-Idempotency-Key"] == request.internal_shipment_id
        assert headers["Accept"] == "application/vnd.usps.labels+json"
        if url.endswith("/label"):
            assert payload["packageDescription"]["weight"] > 2.20
            assert payload["packageDescription"]["mailingDate"]
            assert payload["fromAddress"]["firm"] == "Warehouse"
            assert "lastName" not in payload["fromAddress"]
            raise ShippingProviderError("network_error")
        assert url.endswith("/label-reprint")
        return 200, {
            "labelMetadata": {"trackingNumber": "USPS-1"},
            "labelImage": base64.b64encode(b"%PDF-label").decode(),
        }

    adapter = NativeUSPSAdapter(transport, lambda *args: journal)
    with pytest.raises(ShippingProviderError, match="network_error"):
        adapter.create_shipment(provider, request)
    assert adapter.create_shipment(provider, request).tracking_number == "USPS-1"
    assert sum(url.endswith("/label") for url in calls) == 1


def test_canada_post_transmits_and_downloads_only_same_host_label():
    provider, request, journal = setup(
        "canada_post_native",
        "CA",
        "CAD",
        {
            "username": "user",
            "password": "password",
            "customer_number": "1234567",
            "contract_id": "7654321",
        },
        {"service_code": "DOM.EP", "sandbox": True},
    )

    def transport(method, url, payload=None, headers=None):
        assert url == "https://ct.soa-gw.canadapost.ca/rs/1234567/1234567/shipment"
        assert headers["Content-Type"] == "application/vnd.cpc.shipment-v8+xml"
        root = ET.fromstring(payload)
        assert root.findtext("{*}transmit-shipment") == "true"
        assert root.findtext(".//{*}service-code") == "DOM.EP"
        assert root.findtext(".//{*}company") == "Warehouse"
        assert root.findtext(".//{*}show-packing-instructions") == "false"
        assert len(root.findtext("{*}customer-request-id")) == 32
        assert root.find("{*}cpc-pickup-indicator") is None
        return 200, ET.fromstring(
            "<shipment-info><shipment-id>123</shipment-id>"
            '<tracking-pin>PIN-1</tracking-pin><links><link rel="label" '
            'href="https://ct.soa-gw.canadapost.ca/rs/artifact/123/1/0"/>'
            "</links></shipment-info>"
        )

    def label(url, headers):
        assert url.startswith("https://ct.soa-gw.canadapost.ca/rs/artifact/")
        assert headers["Authorization"].startswith("Basic ")
        return b"%PDF-label"

    assert (
        NativeCanadaPostAdapter(transport, lambda *args: journal, label)
        .create_shipment(provider, request)
        .tracking_number
        == "PIN-1"
    )


def test_canada_post_ambiguous_creation_cannot_create_a_second_paid_shipment():
    provider, request, journal = setup(
        "canada_post_native",
        "CA",
        "CAD",
        {
            "username": "user",
            "password": "password",
            "customer_number": "1234567",
            "contract_id": "7654321",
        },
        {"service_code": "DOM.EP"},
    )
    journal.save(creation_started=True)
    with pytest.raises(ShippingProviderError, match="requires_reconciliation"):
        NativeCanadaPostAdapter(
            lambda *args: (200, ET.fromstring("<shipments/>")), lambda *args: journal
        ).create_shipment(provider, request)


def test_click_drop_uses_raw_auth_and_keeps_delivery_tracking_honest():
    provider, request, journal = setup(
        "royal_mail_native",
        "GB",
        "GBP",
        {"api_key": "click-drop-key"},
        {"oba_account_confirmed": True, "service_code": "TPN"},
    )

    def transport(method, url, payload=None, headers=None, **kwargs):
        assert headers["Authorization"] == "click-drop-key"
        assert url.endswith("/api/v1/orders")
        order = payload["items"][0]
        assert order["label"]["includeLabelInResponse"] is True
        assert order["packages"][0]["weightInGrams"] == 1000
        assert order["subtotal"] == 90 and order["total"] == 100
        assert order["orderTax"] == 0
        return 200, {
            "successCount": 1,
            "createdOrders": [
                {
                    "orderIdentifier": 123,
                    "trackingNumber": "RM-1",
                    "label": base64.b64encode(b"%PDF-label").decode(),
                }
            ],
        }

    adapter = NativeRoyalMailAdapter(transport, lambda *args: journal)
    assert adapter.create_shipment(provider, request).tracking_number == "RM-1"
    with pytest.raises(ShippingProviderError, match="no_delivery_tracking"):
        adapter.track_shipment(provider, None)


@pytest.mark.django_db
def test_click_drop_checkout_uses_actual_store_flat_method_without_fake_carrier_rate(
    monkeypatch,
):
    from apps.orders.tests.factories import build_order_setup
    from apps.shipping.models import (
        ShippingMethod,
        ShippingProvider,
        ShippingRate,
        ShippingZone,
    )
    from apps.shipping.providers.registry import registry
    from apps.shipping.services.options import checkout_shipping_options

    fixture = build_order_setup()
    seller = fixture["sellers"][0]
    warehouse = fixture["inventories"][0].warehouse
    warehouse.country_code = "GB"
    warehouse.save()
    provider = ShippingProvider.objects.create(
        name="Click Drop", code="native-royal", adapter_code="royal_mail_native"
    )
    zone = ShippingZone.objects.create(seller=seller, name="UK", countries=["GB"])
    method = ShippingMethod.objects.create(
        seller=seller,
        provider=provider,
        zone=zone,
        name="Tracked parcel",
        kind="flat",
        currency="GBP",
        service_code="TPN",
    )
    ShippingRate.objects.create(
        method=method, amount="5.00", per_kg="1.00", minimum_weight="0"
    )
    monkeypatch.setattr(
        registry.get("royal_mail_native"), "check_health", lambda provider: True
    )
    result, options = checkout_shipping_options(
        warehouse=warehouse,
        destination={
            "country_code": "GB",
            "state": "England",
            "city": "London",
            "postal_code": "SW1A1AA",
        },
        weight=Decimal("2"),
        declared_value=Decimal("100"),
        currency="GBP",
        choice=str(method.pk),
    )
    assert result.rate == Decimal("7.00")
    assert result.method_id == method.pk
    assert result.service_code == "TPN"
    assert options[0]["rate"] == "7.00"


@pytest.mark.parametrize(
    "adapter,code,country,currency,creds,config",
    [
        (
            NativeUSPSAdapter,
            "usps_native",
            "US",
            "USD",
            {
                "client_id": "id",
                "client_secret": "secret",
                "crid": "1",
                "mid": "1",
                "eps_account_number": "1",
            },
            {},
        ),
        (
            NativeCanadaPostAdapter,
            "canada_post_native",
            "CA",
            "CAD",
            {
                "username": "user",
                "password": "pass",
                "customer_number": "1",
                "contract_id": "1",
            },
            {"service_code": "DOM.EP"},
        ),
        (
            NativeDelhiveryAdapter,
            "delhivery_native",
            "IN",
            "INR",
            {"api_token": "token", "client_name": "Client", "pickup_location": "Main"},
            {"pickup_managed_in_one": True},
        ),
        (
            NativeSendcloudAdapter,
            "sendcloud_native",
            "NL",
            "EUR",
            {"public_key": "public", "private_key": "private"},
            {"shipping_option_code": "postnl:standard"},
        ),
    ],
)
def test_unsupported_reverse_is_rejected_before_any_external_booking(
    adapter, code, country, currency, creds, config
):
    provider, request, journal = setup(code, country, currency, creds, config)
    with pytest.raises(ShippingProviderError):
        adapter(
            lambda *args, **kwargs: pytest.fail("No carrier call allowed"),
            lambda *args: journal,
        ).create_shipment(provider, replace(request, reverse=True))


@pytest.mark.parametrize(
    "country,name,expected",
    [
        ("US", "California", "CA"),
        ("US", "US-CA", "CA"),
        ("US", "New York", "NY"),
        ("CA", "Ontario", "ON"),
        ("CA", "CA-BC", "BC"),
        ("CA", "Quebec", "QC"),
    ],
)
def test_checkout_region_names_are_normalized_for_native_postal_apis(
    country, name, expected
):
    from apps.shipping.providers.regions import region_code

    assert region_code(country, name) == expected


def test_usps_rejects_full_name_territory_routes_before_any_external_request():
    provider, request, journal = setup(
        "usps_native",
        "US",
        "USD",
        {
            "client_id": "id",
            "client_secret": "secret",
            "crid": "1",
            "mid": "1",
            "eps_account_number": "1",
        },
    )
    request.destination["state"] = "Puerto Rico"
    with pytest.raises(ShippingProviderError, match="customs_route"):
        NativeUSPSAdapter(
            lambda *a: pytest.fail("No carrier call"), lambda *a: journal
        ).create_shipment(provider, request)
