import re
from io import BytesIO
from logging import LogRecord
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.otp.models import OTPProvider
from apps.common.request_context import RequestIdFilter
from apps.common.uploads import validate_uploaded_file
from apps.shipping.models import ShippingProvider
from config.settings import base as base_settings

pytestmark = pytest.mark.django_db


def test_readiness_checks_database_and_cache(client):
    response = client.get(reverse("common:readiness"))
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "data": {
            "service": "animorax-api",
            "database": "ok",
            "cache": "ok",
        },
    }


def test_request_id_is_propagated_and_untrusted_values_are_replaced(client):
    supplied = client.get(
        reverse("common:health"),
        headers={"X-Request-ID": "checkout-7f2b"},
    )
    assert supplied.headers["X-Request-ID"] == "checkout-7f2b"

    replaced = client.get(
        reverse("common:health"),
        headers={"X-Request-ID": "invalid request id with spaces"},
    )
    generated = replaced.headers["X-Request-ID"]
    assert generated != "invalid request id with spaces"
    assert re.fullmatch(r"[0-9a-f]{32}", generated)

    record = LogRecord("django.request", 30, __file__, 1, "Denied", (), None)
    record.request = SimpleNamespace(request_id="checkout-7f2b")
    assert RequestIdFilter().filter(record)
    assert record.request_id == "checkout-7f2b"


def test_sqlite_database_is_rejected(monkeypatch, tmp_path):
    database_path = tmp_path / "isolated.sqlite3"
    monkeypatch.setenv("DB_ENGINE", "django.db.backends.sqlite3")
    monkeypatch.setenv("DB_NAME", str(database_path))

    from django.core.exceptions import ImproperlyConfigured

    with pytest.raises(ImproperlyConfigured):
        base_settings.database_config()


def test_upload_validator_accepts_signature_and_rejects_spoof(settings):
    valid = SimpleUploadedFile(
        "proof.png",
        b"\x89PNG\r\n\x1a\n" + b"valid-image-placeholder",
        content_type="image/png",
    )
    assert validate_uploaded_file(valid) is valid
    spoofed = SimpleUploadedFile(
        "proof.png",
        b"<script>alert(1)</script>",
        content_type="image/png",
    )
    with pytest.raises(ValidationError, match="signature"):
        validate_uploaded_file(spoofed)
    settings.MAX_UPLOAD_SIZE = 4
    oversized = SimpleUploadedFile(
        "proof.pdf", b"%PDF-1.7", content_type="application/pdf"
    )
    with pytest.raises(ValidationError, match="size limit"):
        validate_uploaded_file(oversized)


def test_upload_validation_restores_stream_position():
    upload = SimpleUploadedFile(
        "document.pdf", b"%PDF-1.7\ncontent", content_type="application/pdf"
    )
    upload.seek(3)
    position = upload.tell()
    validate_uploaded_file(upload)
    assert upload.tell() == position
    assert isinstance(upload.file, BytesIO)


def test_provider_models_reject_credentials_and_insecure_endpoints():
    with pytest.raises(ValidationError, match="Credential-like"):
        ShippingProvider.objects.create(
            name="Unsafe shipping",
            code="unsafe-shipping",
            adapter_code="manual",
            configuration={"api_secret": "must-not-persist"},
        )
    with pytest.raises(ValidationError, match="must use HTTPS"):
        ShippingProvider.objects.create(
            name="Insecure shipping",
            code="insecure-shipping",
            adapter_code="custom_http",
            configuration={"rate_endpoint": "http://carrier.example/rate"},
        )
    with pytest.raises(ValidationError, match="environment-variable"):
        OTPProvider.objects.create(
            name="Unsafe OTP",
            code="unsafe-otp",
            adapter_code="custom_http",
            credential_env_var="literal-secret-value",
        )
