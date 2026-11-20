import uuid
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone

from .crypto import (
    decrypt_purchase_code,
    encrypt_purchase_code,
    issue_license_token,
    normalize_purchase_code,
    purchase_code_hash,
    verify_license_token,
)
from .domains import normalize_domain, validate_staging_domain
from .exceptions import (
    LicenseEntitlementError,
    LicenseError,
    LicenseTokenError,
    LicenseVerificationError,
)
from .models import (
    LicenseActivation,
    LicenseAuditEvent,
    LicenseProduct,
    LicensePurchase,
    LicenseRelease,
)
from .providers import get_sale_verifier


def _audit(
    action,
    activation=None,
    ip=None,
    safe_code="",
    metadata=None,
    **fields,
):
    LicenseAuditEvent.objects.create(
        action=action,
        activation=activation,
        domain=fields.get("domain", activation.domain if activation else ""),
        installation_id=fields.get(
            "installation_id",
            activation.installation_id if activation else None,
        ),
        safe_code=safe_code,
        requested_ip=ip,
        metadata=metadata or {},
    )


def _safe_code(value):
    clean = value.strip()
    return f"…{clean[-6:]}" if len(clean) >= 6 else "redacted"


def record_rejection(
    *, purchase_code, domain="", installation_id=None, ip=None, error=None
):
    _audit(
        LicenseAuditEvent.Action.REJECT,
        ip=ip,
        safe_code=_safe_code(purchase_code),
        domain=(domain or "")[:253],
        installation_id=installation_id,
        metadata={"reason": type(error).__name__ if error else "rejected"},
    )


@transaction.atomic
def activate_license(
    *,
    product_code,
    purchase_code,
    customer_email,
    domain,
    installation_id,
    app_version,
    environment,
    ip=None,
    verifier=None,
):
    product = (
        LicenseProduct.objects.select_for_update()
        .filter(code=product_code, is_active=True)
        .first()
    )
    safe_code = _safe_code(purchase_code)
    if not product:
        _audit(LicenseAuditEvent.Action.REJECT, ip=ip, safe_code=safe_code)
        raise LicenseVerificationError("The product is not available for activation.")
    normalized = normalize_domain(domain, environment=environment)
    purchase_code = normalize_purchase_code(purchase_code)
    sale = (verifier or get_sale_verifier()).verify(purchase_code)
    if sale.item_id != product.envato_item_id:
        _audit(
            LicenseAuditEvent.Action.REJECT,
            ip=ip,
            safe_code=safe_code,
            domain=normalized,
            metadata={"reason": "item_mismatch"},
        )
        raise LicenseVerificationError("The purchase code is for a different item.")
    now = timezone.now()
    digest = purchase_code_hash(purchase_code)
    purchase, created = LicensePurchase.objects.select_for_update().get_or_create(
        purchase_code_hash=digest,
        defaults={
            "product": product,
            "encrypted_purchase_code": encrypt_purchase_code(purchase_code),
            "buyer_username": sale.buyer_username,
            "customer_email": customer_email,
            "license_type": sale.license_type,
            "purchased_at": sale.purchased_at,
            "supported_until": sale.supported_until,
            "last_verified_at": now,
        },
    )
    if purchase.product_id != product.id or purchase.is_revoked:
        raise LicenseVerificationError("The purchase is not eligible for activation.")
    if not created:
        purchase.customer_email = customer_email
        purchase.buyer_username = sale.buyer_username
        purchase.license_type = sale.license_type
        purchase.supported_until = sale.supported_until
        purchase.last_verified_at = now
        purchase.save(
            update_fields=(
                "customer_email",
                "buyer_username",
                "license_type",
                "supported_until",
                "last_verified_at",
                "updated_at",
            )
        )
    installation_id = uuid.UUID(str(installation_id))
    existing = purchase.activations.filter(
        installation_id=installation_id,
        domain=normalized,
        environment=environment,
        status=LicenseActivation.Status.ACTIVE,
    ).first()
    if existing:
        existing.app_version = app_version
        existing.last_validated_at = now
        existing.grace_expires_at = now + timedelta(
            seconds=settings.LICENSE_GRACE_PERIOD_SECONDS
        )
        existing.token_id = uuid.uuid4()
        existing.save()
        _audit(
            LicenseAuditEvent.Action.ACTIVATE,
            existing,
            ip,
            safe_code,
            metadata={"idempotent": True},
        )
        return existing, issue_license_token(existing), False
    active = purchase.activations.filter(status=LicenseActivation.Status.ACTIVE)
    if environment == LicenseActivation.Environment.PRODUCTION:
        production_count = active.filter(environment=environment).count()
        if production_count >= product.maximum_production_activations:
            _audit(
                LicenseAuditEvent.Action.REJECT,
                ip=ip,
                safe_code=safe_code,
                domain=normalized,
                installation_id=installation_id,
                metadata={"reason": "activation_limit"},
            )
            raise LicenseEntitlementError(
                "The production activation limit has been reached."
            )
    else:
        production_domains = list(
            active.filter(
                environment=LicenseActivation.Environment.PRODUCTION
            ).values_list("domain", flat=True)
        )
        if not production_domains:
            raise LicenseEntitlementError(
                "Activate the production domain before staging."
            )
        if not any(
            _staging_domain_matches(normalized, production_domain)
            for production_domain in production_domains
        ):
            raise LicenseVerificationError(
                "Staging must use a stage/dev/test subdomain of an active "
                "production domain."
            )
    activation = LicenseActivation.objects.create(
        purchase=purchase,
        installation_id=installation_id,
        domain=normalized,
        environment=environment,
        app_version=app_version,
        last_validated_at=now,
        grace_expires_at=now + timedelta(seconds=settings.LICENSE_GRACE_PERIOD_SECONDS),
    )
    _audit(
        LicenseAuditEvent.Action.ACTIVATE,
        activation,
        ip,
        safe_code,
    )
    return activation, issue_license_token(activation), True


def _staging_domain_matches(domain, production_domain):
    try:
        validate_staging_domain(domain, production_domain)
    except LicenseVerificationError:
        return False
    return True


def _active_activation(token, *, domain, installation_id):
    normalized = normalize_domain(domain)
    payload = verify_license_token(
        token,
        domain=normalized,
        installation_id=installation_id,
    )
    activation = (
        LicenseActivation.objects.select_related("purchase__product")
        .filter(
            id=payload["sub"],
            token_id=payload["jti"],
            status=LicenseActivation.Status.ACTIVE,
            purchase__is_revoked=False,
        )
        .first()
    )
    if not activation:
        raise LicenseTokenError("The license token is no longer active.")
    return activation, payload


@transaction.atomic
def validate_license(*, token, domain, installation_id, app_version, ip=None):
    activation, _ = _active_activation(
        token,
        domain=domain,
        installation_id=installation_id,
    )
    now = timezone.now()
    activation.app_version = app_version
    activation.last_validated_at = now
    activation.grace_expires_at = now + timedelta(
        seconds=settings.LICENSE_GRACE_PERIOD_SECONDS
    )
    activation.token_id = uuid.uuid4()
    activation.save()
    _audit(LicenseAuditEvent.Action.VALIDATE, activation, ip)
    return activation, issue_license_token(activation)


@transaction.atomic
def deactivate_license(*, token, domain, installation_id, ip=None):
    activation, _ = _active_activation(
        token,
        domain=domain,
        installation_id=installation_id,
    )
    activation.status = LicenseActivation.Status.DEACTIVATED
    activation.deactivated_at = timezone.now()
    activation.save(update_fields=("status", "deactivated_at", "updated_at"))
    _audit(LicenseAuditEvent.Action.DEACTIVATE, activation, ip)
    return activation


@transaction.atomic
def transfer_license(
    *,
    token,
    domain,
    installation_id,
    new_domain,
    new_installation_id,
    app_version,
    ip=None,
):
    old, _ = _active_activation(
        token,
        domain=domain,
        installation_id=installation_id,
    )
    if old.environment != LicenseActivation.Environment.PRODUCTION:
        raise LicenseEntitlementError("Only production activations can transfer.")
    normalized = normalize_domain(new_domain)
    new_installation_id = uuid.UUID(str(new_installation_id))
    old.status = LicenseActivation.Status.TRANSFERRED
    old.deactivated_at = timezone.now()
    old.save(update_fields=("status", "deactivated_at", "updated_at"))
    now = timezone.now()
    replacement = LicenseActivation.objects.create(
        purchase=old.purchase,
        domain=normalized,
        installation_id=new_installation_id,
        environment=old.environment,
        app_version=app_version,
        last_validated_at=now,
        grace_expires_at=now + timedelta(seconds=settings.LICENSE_GRACE_PERIOD_SECONDS),
    )
    _audit(
        LicenseAuditEvent.Action.TRANSFER,
        replacement,
        ip,
        metadata={"from_activation_id": str(old.id)},
    )
    return replacement, issue_license_token(replacement)


def _version_key(value):
    parts = []
    for part in value.replace("-", ".").split("."):
        try:
            parts.append((0, int(part)))
        except ValueError:
            parts.append((1, part.casefold()))
    return tuple(parts)


def _supported_for(purchase, release):
    return not release.requires_active_support or (
        purchase.supported_until is not None
        and purchase.supported_until >= release.published_at
    )


def refresh_support_window(purchase, *, verifier=None):
    """Pick up support renewals bought on CodeCanyon after activation.

    Envato is consulted at most once per LICENSE_SUPPORT_REFRESH_SECONDS per
    purchase. Envato outages keep the stored window instead of failing.
    """
    now = timezone.now()
    interval = timedelta(seconds=settings.LICENSE_SUPPORT_REFRESH_SECONDS)
    if purchase.last_verified_at and now - purchase.last_verified_at < interval:
        return purchase
    try:
        sale = (verifier or get_sale_verifier()).verify(
            decrypt_purchase_code(purchase.encrypted_purchase_code)
        )
    except LicenseError:
        return purchase
    if sale.item_id != purchase.product.envato_item_id:
        return purchase
    purchase.supported_until = sale.supported_until
    purchase.license_type = sale.license_type
    purchase.last_verified_at = now
    purchase.save(
        update_fields=(
            "supported_until",
            "license_type",
            "last_verified_at",
            "updated_at",
        )
    )
    return purchase


def check_release(
    *,
    token,
    domain,
    installation_id,
    current_version,
    ip=None,
    verifier=None,
):
    activation, _ = _active_activation(
        token,
        domain=domain,
        installation_id=installation_id,
    )
    releases = list(
        LicenseRelease.objects.filter(
            product=activation.purchase.product,
            is_active=True,
        )
    )
    newer = [
        release
        for release in releases
        if _version_key(release.version) > _version_key(current_version)
    ]
    purchase = activation.purchase
    if newer and not any(_supported_for(purchase, item) for item in newer):
        purchase = refresh_support_window(purchase, verifier=verifier)
    eligible = [release for release in newer if _supported_for(purchase, release)]
    release = max(
        eligible,
        key=lambda item: _version_key(item.version),
        default=None,
    )
    _audit(
        LicenseAuditEvent.Action.RELEASE_CHECK,
        activation,
        ip,
        metadata={"update_available": bool(release)},
    )
    if not release:
        return None, None
    signed = signing.dumps(
        {
            "activation": str(activation.id),
            "release": str(release.id),
        },
        salt="licensing.release.download",
        compress=True,
    )
    return release, signed


def resolve_download(signed_value, *, ip=None):
    try:
        payload = signing.loads(
            signed_value,
            salt="licensing.release.download",
            max_age=settings.LICENSE_UPDATE_URL_TTL_SECONDS,
        )
    except signing.BadSignature as error:
        raise LicenseTokenError("The update link is invalid or expired.") from error
    activation = (
        LicenseActivation.objects.select_related("purchase")
        .filter(
            id=payload.get("activation"),
            status=LicenseActivation.Status.ACTIVE,
            purchase__is_revoked=False,
        )
        .first()
    )
    release = LicenseRelease.objects.filter(
        id=payload.get("release"),
        is_active=True,
    ).first()
    if (
        not activation
        or not release
        or release.product_id != activation.purchase.product_id
    ):
        raise LicenseEntitlementError("The update is no longer available.")
    if release.requires_active_support and (
        not activation.purchase.supported_until
        or activation.purchase.supported_until < release.published_at
    ):
        raise LicenseEntitlementError("Active support is required for this update.")
    _audit(LicenseAuditEvent.Action.DOWNLOAD, activation, ip)
    return release
