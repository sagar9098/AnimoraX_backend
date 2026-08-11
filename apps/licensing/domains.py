import ipaddress

from .exceptions import LicenseVerificationError


def normalize_domain(value, *, environment="production"):
    raw = (value or "").strip()
    if not raw or "://" in raw or any(char in raw for char in "/?#@"):
        raise LicenseVerificationError(
            "Provide a bare domain without a scheme, path, query, or credentials."
        )
    if ":" in raw:
        raise LicenseVerificationError("Ports are not permitted in licensed domains.")
    domain = raw.rstrip(".").casefold()
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise LicenseVerificationError("The domain is invalid.") from error
    if len(domain) > 253 or any(
        not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
        for label in domain.split(".")
    ):
        raise LicenseVerificationError("The domain is invalid.")
    try:
        ipaddress.ip_address(domain)
    except ValueError:
        pass
    else:
        raise LicenseVerificationError("IP addresses cannot be licensed.")
    if environment == "production" and (domain == "localhost" or "." not in domain):
        raise LicenseVerificationError(
            "Production activations require a public domain."
        )
    return domain


def validate_staging_domain(domain, production_domain):
    is_child = domain.endswith(f".{production_domain}")
    labels = set(domain[: -len(production_domain)].strip(".").split("."))
    if not is_child or not labels.intersection({"staging", "stage", "dev", "test"}):
        raise LicenseVerificationError(
            "Staging must use a stage/dev/test subdomain of the production domain."
        )


def request_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (
        forwarded.split(",", 1)[0] if forwarded else request.META.get("REMOTE_ADDR")
    ) or None
