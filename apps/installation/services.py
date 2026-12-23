"""Buyer-side licence lifecycle: activate, re-check, update notice, release."""

from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.licensing.crypto import normalize_purchase_code, verify_license_token
from apps.licensing.exceptions import LicenseConfigurationError, LicenseTokenError

from . import client
from .enforcement import clear_licence_state_cache
from .models import InstallationLicence

STATUS_NOT_ACTIVATED = "not_activated"
STATUS_ACTIVE = "active"
STATUS_GRACE = "grace"
STATUS_INVALID = "invalid"
STATUS_UNVERIFIABLE = "unverifiable"


def _version_key(value):
    parts = []
    for part in (value or "").replace("-", ".").split("."):
        try:
            parts.append((0, int(part)))
        except ValueError:
            parts.append((1, part.casefold()))
    return tuple(parts)


def _clean_domain(value):
    return (value or "").strip().rstrip(".").casefold()


def _claims(licence):
    """Verify the stored token locally with the author's public key."""
    if not licence.token:
        return STATUS_NOT_ACTIVATED, None
    try:
        claims = verify_license_token(
            licence.token,
            domain=licence.domain,
            installation_id=licence.installation_id,
        )
    except LicenseConfigurationError:
        return STATUS_UNVERIFIABLE, None
    except LicenseTokenError:
        return STATUS_INVALID, None
    if claims.get("product") != settings.LICENSE_PRODUCT_CODE:
        return STATUS_INVALID, None
    mode = STATUS_ACTIVE if claims["validation_mode"] == "online" else STATUS_GRACE
    return mode, claims


def _timestamp(value):
    if not value:
        return None
    return datetime.fromtimestamp(int(value), tz=UTC)


def licence_status(licence=None):
    licence = licence or InstallationLicence.load()
    status, claims = _claims(licence)
    update_available = bool(
        licence.latest_version
        and _version_key(licence.latest_version) > _version_key(settings.APP_VERSION)
    )
    return {
        "status": status,
        "is_activated": status in {STATUS_ACTIVE, STATUS_GRACE},
        "domain": licence.domain,
        "environment": licence.environment,
        "installation_id": str(licence.installation_id),
        "customer_email": licence.customer_email,
        "purchase_code_hint": licence.purchase_code_hint,
        "activated_at": licence.activated_at,
        "last_checked_at": licence.last_checked_at,
        "last_error": licence.last_error,
        "support_until": _timestamp(claims.get("support_until")) if claims else None,
        "expires_at": _timestamp(claims.get("expires_at")) if claims else None,
        "grace_until": _timestamp(claims.get("grace_until")) if claims else None,
        "app_version": settings.APP_VERSION,
        "latest_version": licence.latest_version,
        "update_available": update_available,
        "update_download_available": bool(
            update_available and licence.update_download_available
        ),
        "release_notes": licence.release_notes if update_available else "",
        "server_configured": bool(settings.LICENSE_SERVER_URL),
        "server_role": "customer",
    }


def _token_body(licence):
    return {
        "token": licence.token,
        "domain": licence.domain,
        "installation_id": str(licence.installation_id),
    }


def _record_release(licence, data):
    licence.update_download_available = bool(data.get("download_url"))
    if data.get("update_available"):
        licence.latest_version = str(data.get("version") or "")[:32]
        licence.release_notes = str(data.get("release_notes") or "")
    else:
        licence.latest_version = ""
        licence.release_notes = ""


@transaction.atomic
def activate(
    *, purchase_code, customer_email, domain, environment, platform_code="envato"
):
    licence = InstallationLicence.objects.select_for_update().get(
        pk=InstallationLicence.load().pk
    )
    code = normalize_purchase_code(purchase_code)
    domain = _clean_domain(domain)
    data = client.call(
        "activate",
        {
            "product_code": settings.LICENSE_PRODUCT_CODE,
            "purchase_code": code,
            "platform_code": platform_code,
            "customer_email": customer_email,
            "domain": domain,
            "installation_id": str(licence.installation_id),
            "app_version": settings.APP_VERSION,
            "environment": environment,
        },
    )
    token = str(data.get("token") or "")
    domain = str(data.get("domain") or domain)
    try:
        verify_license_token(
            token, domain=domain, installation_id=licence.installation_id
        )
    except LicenseConfigurationError as error:
        raise client.LicenceServerError(
            "Set LICENSE_ED25519_PUBLIC_KEY to the author's public key, then retry."
        ) from error
    except LicenseTokenError as error:
        raise client.LicenceServerError(
            "The licence server returned a token this installation cannot verify. "
            "Check LICENSE_ED25519_PUBLIC_KEY and LICENSE_ISSUER."
        ) from error
    now = timezone.now()
    licence.token = token
    licence.domain = domain
    licence.environment = environment
    licence.customer_email = customer_email
    licence.purchase_code_hint = code[-4:]
    licence.activated_at = now
    licence.last_checked_at = now
    licence.last_error = ""
    licence.save()
    clear_licence_state_cache()
    check_for_update(licence, quiet=True)
    return licence


def refresh(*, force=False, licence=None):
    """Re-validate online and refresh the update notice.

    Network or server problems never remove a valid licence: the signed token
    keeps the installation in its grace window until the next successful check.
    """
    licence = licence or InstallationLicence.load()
    if not licence.token:
        return licence
    interval = timedelta(seconds=settings.LICENSE_CLIENT_REFRESH_SECONDS)
    if (
        not force
        and licence.last_checked_at
        and timezone.now() - licence.last_checked_at < interval
    ):
        return licence
    try:
        data = client.call(
            "validate",
            {**_token_body(licence), "app_version": settings.APP_VERSION},
        )
    except client.LicenceServerRejected as error:
        # An explicitly replaced/revoked installation cannot keep using offline grace.
        licence.token = ""
        licence.last_error = str(error)[:255]
    except client.LicenceServerError as error:
        licence.last_error = str(error)[:255]
    else:
        token = str(data.get("token") or "")
        try:
            verify_license_token(
                token, domain=licence.domain, installation_id=licence.installation_id
            )
        except (LicenseTokenError, LicenseConfigurationError):
            licence.last_error = "The licence server returned an unverifiable token."
        else:
            licence.token = token
            licence.last_error = ""
    licence.last_checked_at = timezone.now()
    licence.save()
    clear_licence_state_cache()
    check_for_update(licence, quiet=True)
    return licence


def check_for_update(licence=None, *, quiet=False):
    licence = licence or InstallationLicence.load()
    if not licence.token:
        return None
    try:
        data = client.call(
            "releases/check",
            {**_token_body(licence), "current_version": settings.APP_VERSION},
        )
    except client.LicenceServerError:
        if quiet:
            return None
        raise
    _record_release(licence, data)
    licence.save(update_fields=("latest_version", "release_notes", "updated_at"))
    return data


def update_download_link():
    """Return a fresh short-lived signed download URL for the newest release."""
    data = check_for_update()
    if not data or not data.get("update_available") or not data.get("download_url"):
        raise client.LicenceServerError("No update is available for this licence.")
    return data


@transaction.atomic
def deactivate():
    licence = InstallationLicence.objects.select_for_update().get(
        pk=InstallationLicence.load().pk
    )
    if not licence.token:
        return licence
    try:
        client.call("deactivate", _token_body(licence))
    except client.LicenceServerError as error:
        # An already-inactive licence can be cleared locally; anything else
        # must reach the server so the activation slot is really released.
        if isinstance(error, client.LicenceServerUnavailable):
            raise
    licence.token = ""
    licence.activated_at = None
    licence.last_error = ""
    licence.latest_version = ""
    licence.release_notes = ""
    licence.save()
    clear_licence_state_cache()
    return licence
