"""Carrier-specific encrypted credentials with isolated store overrides."""

import base64
import hashlib
import json
import os

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from rest_framework.exceptions import ValidationError

from .providers.base import ShippingProviderError

NATIVE_FIELDS = {
    "dhl_express_native": [
        ("username", "DHL API Key / Username"),
        ("password", "DHL API Secret / Password"),
        ("account_number", "DHL account number"),
    ],
    "shiprocket_native": [
        ("email", "Shiprocket API-user email"),
        ("password", "Shiprocket API-user password"),
        ("pickup_location", "Registered pickup location name"),
    ],
    "australia_post_native": [
        ("api_key", "Australia Post API key"),
        ("password", "API password"),
        ("account_number", "10-digit Australia Post account number"),
    ],
    "easyship_native": [("access_token", "Easyship API access token")],
    "shippo_native": [("api_token", "Shippo API token")],
    "easypost_native": [("api_key", "EasyPost API key")],
    "delhivery_native": [
        ("api_token", "Delhivery API token"),
        ("client_name", "Registered client name"),
        ("pickup_location", "Registered pickup location name"),
    ],
    "sendcloud_native": [
        ("public_key", "Sendcloud public API key"),
        ("private_key", "Sendcloud private API key"),
    ],
    "royal_mail_native": [("api_key", "Click & Drop authorisation key")],
    "canada_post_native": [
        ("username", "Canada Post API username"),
        ("password", "Canada Post API password"),
        ("customer_number", "Canada Post customer number"),
        ("contract_id", "Canada Post contract ID"),
    ],
    "usps_native": [
        ("client_id", "USPS Consumer / Client ID"),
        ("client_secret", "USPS Consumer / Client Secret"),
        ("crid", "USPS CRID"),
        ("mid", "USPS Mailer ID"),
        ("eps_account_number", "USPS EPS account number"),
    ],
}
# Bridge (custom connector) carriers still get their own carrier-issued fields.
# The connector access token authenticates the bridge itself; the carrier fields
# are optional, encrypted like native ones and forwarded to the bridge request as
# ``carrier_credentials`` so one bridge can serve several carrier accounts.
BRIDGE_TOKEN_FIELD = ("bridge_token", "Connector access token")
BRIDGE_FIELDS = {
    "dtdc": [
        ("api_key", "DTDC API key"),
        ("customer_code", "DTDC customer code"),
        ("tracking_username", "DTDC tracking API username"),
        ("tracking_password", "DTDC tracking API password"),
    ],
    "xpressbees": [
        ("email", "XpressBees account email"),
        ("password", "XpressBees account password"),
    ],
    **{
        legacy: NATIVE_FIELDS[f"{legacy}_native"]
        for legacy in (
            "delhivery",
            "shiprocket",
            "dhl_express",
            "australia_post",
            "canada_post",
            "usps",
            "royal_mail",
            "easyship",
            "shippo",
            "easypost",
            "sendcloud",
        )
    },
}


def bridge_carrier_credentials(provider, adapter=None):
    """Carrier-issued values a bridge connector receives (never the bridge token)."""
    adapter = adapter or getattr(provider, "adapter_code", "")
    keys = {key for key, _ in BRIDGE_FIELDS.get(adapter, [])}
    if not keys:
        return {}
    return {
        key: value for key, value in values(provider, adapter).items() if key in keys
    }


POLLING_ONLY = {
    "dhl_express_native",
    "easyship_native",
    "australia_post_native",
    "delhivery_native",
    "sendcloud_native",
    "royal_mail_native",
    "canada_post_native",
    "usps_native",
}
BUNDLES = {
    "dhl_express_native",
    "shiprocket_native",
    "australia_post_native",
    "delhivery_native",
    "sendcloud_native",
    "canada_post_native",
    "usps_native",
}
DOCS = {
    "dhl_express_native": (
        "https://developer.dhl.com/api-reference/dhl-express-mydhl-api"
    ),
    "shiprocket_native": "https://apidocs.shiprocket.in/",
    "australia_post_native": (
        "https://developers.auspost.com.au/apis/shipping-and-tracking"
    ),
    "easyship_native": "https://developers.easyship.com/reference/authentication",
    "shippo_native": "https://docs.goshippo.com/api-reference/overview",
    "easypost_native": "https://docs.easypost.com/docs/authentication",
    "delhivery_native": "https://one.delhivery.com/developer-portal/documents/b2c/",
    "sendcloud_native": "https://sendcloud.dev/api/v3/shipments",
    "royal_mail_native": "https://api.parcel.royalmail.com/",
    "canada_post_native": (
        "https://www.canadapost-postescanada.ca/info/mc/business/productsservices/developers/services/default.jsf"
    ),
    "usps_native": "https://developers.usps.com/getting-started",
}

SETTINGS = {
    "dhl_express_native": [
        ("sandbox", "Use DHL test environment", "boolean"),
        (
            "product_code",
            "DHL product code (optional; leave blank for the cheapest product)",
            "text",
        ),
    ],
    "australia_post_native": [
        ("sandbox", "Use Australia Post test environment", "boolean"),
        ("product_id", "Contract product ID", "text"),
    ],
    "delhivery_native": [
        ("sandbox", "Use Delhivery staging environment", "boolean"),
        ("billing_mode", "Billing mode (S = Surface, E = Express)", "text"),
        (
            "pickup_managed_in_one",
            (
                "I will schedule pickup in Delhivery One, "
                "or my account has auto-pickup enabled"
            ),
            "boolean",
        ),
    ],
    "sendcloud_native": [
        ("shipping_option_code", "Shipping option code", "text"),
        ("contract_id", "Contract ID (optional)", "number"),
    ],
    "royal_mail_native": [
        ("oba_account_confirmed", "This is a Click & Drop OBA account", "boolean"),
        ("service_code", "Royal Mail service code", "text"),
        (
            "shipping_account_name",
            "Shipping account name (required if multiple)",
            "text",
        ),
        ("package_format", "Package format (for example parcel)", "text"),
    ],
    "canada_post_native": [
        ("sandbox", "Use Canada Post development environment", "boolean"),
        ("service_code", "Contract service code (for example DOM.EP)", "text"),
        (
            "scheduled_pickup",
            "My contract includes scheduled warehouse pickup",
            "boolean",
        ),
    ],
    "usps_native": [
        ("sandbox", "Use USPS TEM environment", "boolean"),
        ("mail_class", "Mail class (for example USPS_GROUND_ADVANTAGE)", "text"),
        ("price_type", "Price type (COMMERCIAL or CONTRACT)", "text"),
        (
            "processing_category",
            "Processing category (MACHINABLE or NONSTANDARD)",
            "text",
        ),
        ("rate_indicator", "Rate indicator (for example SP)", "text"),
    ],
}
NOTES = {
    "shiprocket_native": (
        "Create a dedicated API user in Shiprocket Settings > API. Use its "
        "email/password and an exact registered pickup location name. Domestic "
        "India forward shipments only."
    ),
    "dhl_express_native": (
        "Use MyDHL Express API credentials, not your customer portal login. "
        "Account must be enabled for the selected environment. COD/reverse "
        "pickup are not enabled; label cancellation requires carrier support."
    ),
    "australia_post_native": (
        "Requires an eParcel contract, 10-digit Australia Post account number "
        "and contract product ID. Domestic AUD, one parcel. StarTrack accounts "
        "are not supported. Cancellation requires carrier support."
    ),
    "delhivery_native": (
        "Use the token and case-sensitive client/pickup names from Delhivery "
        "One. Select staging only with a staging token. Domestic INR, one "
        "parcel. Rates are estimates; schedule pickup in One or enable account "
        "auto-pickup. Reverse/QC is not enabled."
    ),
    "sendcloud_native": (
        "Uses Sendcloud API v3. Enter a shipping option code and optionally a "
        "contract ID. Domestic prepaid, one parcel. Sendcloud has no separate "
        "sandbox host. Cancellation may remain queued until the carrier confirms "
        "it."
    ),
    "royal_mail_native": (
        "Requires Click & Drop OBA (not OLP). Configure a flat/free shipping "
        "method with a service code; Click & Drop has no carrier rate API. "
        "Complete daily manifesting in Click & Drop before handover. Delivery "
        "tracking uses the Royal Mail portal; this API does not report delivered "
        "scans."
    ),
    "canada_post_native": (
        "Requires Developer Program API credentials and a parcel contract. "
        "Domestic CAD, one parcel; province must be a two-letter code. Shipments "
        "are transmitted to the contract account. Arrange pickup/drop-off. A "
        "transmitted label needs a carrier-approved refund; a void request is "
        "not a refund."
    ),
    "usps_native": (
        "Requires OAuth application approval, USPS Ship Labels enrolment, CRID, "
        "MID and an active EPS account. Domestic USD prepaid, one parcel. Use "
        "two-letter state codes. Territories/military and customs shipments are "
        "excluded. A submitted postage refund is not a confirmed cancellation."
    ),
}


def schema(adapter):
    if adapter in NATIVE_FIELDS:
        result = [
            {"key": key, "label": label, "required": True}
            for key, label in NATIVE_FIELDS[adapter]
        ]
    elif adapter == "manual":
        result = []
    else:
        result = [
            {
                "key": BRIDGE_TOKEN_FIELD[0],
                "label": BRIDGE_TOKEN_FIELD[1],
                "required": True,
            },
            *(
                {"key": key, "label": label, "required": False}
                for key, label in BRIDGE_FIELDS.get(adapter, [])
            ),
        ]
    if adapter not in POLLING_ONLY:
        result.append(
            {
                "key": "webhook_secret",
                "label": "Webhook token"
                if adapter == "shiprocket_native"
                else "Webhook signing secret",
                "required": False,
            }
        )
    return {
        "mode": "manual"
        if adapter == "manual"
        else "direct"
        if adapter in NATIVE_FIELDS
        else "legacy_bridge",
        "fields": result,
        "documentation_url": DOCS.get(adapter, ""),
        "tracking_mode": "carrier_portal"
        if adapter == "royal_mail_native"
        else "polling"
        if adapter in POLLING_ONLY
        else "webhook_or_polling",
        "setup_notes": NOTES.get(adapter, ""),
        "settings": [
            {"key": key, "label": label, "type": kind}
            for key, label, kind in SETTINGS.get(adapter, [])
        ],
    }


def _cipher():
    key = hashlib.sha256(
        (settings.SECRET_KEY + ":shipping-credentials:v1").encode()
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def stored(owner):
    value = getattr(owner, "encrypted_credentials", b"")
    if not value:
        return {}
    try:
        values = json.loads(_cipher().decrypt(bytes(value)))
        if not isinstance(values, dict):
            raise ValueError
        return values
    except (InvalidToken, ValueError, TypeError) as error:
        raise ShippingProviderError("credentials_unavailable") from error


def values(provider, adapter=None):
    adapter = adapter or getattr(provider, "adapter_code", "custom_http")
    raw = os.getenv(getattr(provider, "credential_env_var", ""), "")
    if adapter in BUNDLES:
        try:
            previous = json.loads(raw) if raw else {}
            if not isinstance(previous, dict):
                previous = {}
        except (ValueError, TypeError):
            previous = {}
    else:
        fields = NATIVE_FIELDS.get(adapter, [("bridge_token", "Bridge token")])
        previous = {fields[0][0]: raw} if raw and fields else {}
    previous["webhook_secret"] = os.getenv(
        getattr(provider, "webhook_secret_env_var", ""), ""
    )
    return {
        key: value
        for key, value in {**previous, **stored(provider)}.items()
        if isinstance(value, str) and value.strip()
    }


def payload(provider, adapter=None):
    adapter = adapter or getattr(provider, "adapter_code", "custom_http")
    data = values(provider, adapter)
    if adapter in BUNDLES:
        return json.dumps(data)
    fields = NATIVE_FIELDS.get(adapter, [("bridge_token", "Bridge token")])
    return data.get(fields[0][0], "") if fields else ""


def webhook_secret(provider):
    return values(provider).get("webhook_secret", "")


def status(owner, adapter=None):
    adapter = adapter or (
        owner.adapter_code
        if hasattr(owner, "adapter_code")
        else owner.provider.adapter_code
    )
    try:
        if hasattr(owner, "provider"):
            from copy import copy

            provider = copy(owner.provider)
            provider.encrypted_credentials = owner.encrypted_credentials
            provider.credential_env_var = owner.credential_env_var
            provider.webhook_secret_env_var = owner.webhook_secret_env_var
        else:
            provider = owner
        data = values(provider)
        saved = stored(provider)
        fields = {
            field["key"]: "saved"
            if saved.get(field["key"])
            else "environment"
            if data.get(field["key"])
            else "missing"
            for field in schema(adapter)["fields"]
        }
        ready = all(
            data.get(field["key"])
            for field in schema(adapter)["fields"]
            if field["required"]
        )
        return {"ready": bool(ready), "fields": fields, "decryption_error": False}
    except ShippingProviderError:
        return {"ready": False, "fields": {}, "decryption_error": True}


def apply_credentials(owner, adapter, supplied):
    allowed = {field["key"] for field in schema(adapter)["fields"]}
    if set(supplied) - allowed:
        raise ValidationError(
            {"credentials": "Unsupported credential field for this carrier."}
        )
    try:
        previous = stored(owner)
    except ShippingProviderError as error:
        raise ValidationError(
            {
                "credentials": (
                    "Saved credentials cannot be decrypted. "
                    "Restore the original application SECRET_KEY."
                )
            }
        ) from error
    merged = {
        **previous,
        **{key: value for key, value in supplied.items() if value.strip()},
    }
    if (
        adapter == "australia_post_native"
        and merged.get("account_number")
        and (
            not merged["account_number"].isdigit()
            or len(merged["account_number"]) != 10
        )
    ):
        raise ValidationError(
            {"credentials": "Australia Post requires a 10-digit account number."}
        )
    if merged == previous:
        return getattr(owner, "encrypted_credentials", b"")
    return _cipher().encrypt(json.dumps(merged).encode()) if merged else b""
