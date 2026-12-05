import hashlib
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.common.models import MediaAsset, MediaStorageSettings

pytestmark = pytest.mark.django_db


@pytest.fixture
def media_client(tmp_path, settings):
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private-media"
    settings.MEDIA_STORAGE_BACKEND = "local"
    settings.MEDIA_SCANNER_BACKEND = "signature"
    user = User.objects.create_user(
        email="media-owner@example.com",
        password="Strong-test-password-123",
    )
    client = APIClient()
    client.force_authenticate(user)
    return client, user


def issue(client, *, name, content_type, content, purpose="return_evidence"):
    response = client.post(
        "/api/v1/uploads/",
        {
            "purpose": purpose,
            "original_name": name,
            "content_type": content_type,
            "size": len(content),
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    return response.json()["data"]


def backend_path(upload_url):
    parsed = urlsplit(upload_url)
    return parsed.path.replace("/api/backend/", "/api/v1/") + (
        f"?{parsed.query}" if parsed.query else ""
    )


def test_signed_upload_is_scanned_private_and_one_time(media_client):
    client, owner = media_client
    content = b"\x89PNG\r\n\x1a\n" + b"safe-return-evidence"
    intent = issue(
        client,
        name="damage.png",
        content_type="image/png",
        content=content,
    )
    uploaded = client.post(
        backend_path(intent["upload_url"]),
        {
            "file": SimpleUploadedFile(
                "ignored.png",
                content,
                content_type="image/png",
            )
        },
        format="multipart",
    )
    assert uploaded.status_code == 200, uploaded.json()
    data = uploaded.json()["data"]
    assert data["status"] == MediaAsset.Status.CLEAN
    assert data["sha256"] == hashlib.sha256(content).hexdigest()
    assert data["download_path"].endswith(f"/uploads/{intent['id']}/download/")

    repeated = client.post(
        backend_path(intent["upload_url"]),
        {
            "file": SimpleUploadedFile(
                "damage.png",
                content,
                content_type="image/png",
            )
        },
        format="multipart",
    )
    assert repeated.status_code == 400
    MediaAsset.objects.filter(pk=intent["id"]).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    repeated_after_expiry = client.post(
        backend_path(intent["upload_url"]),
        {
            "file": SimpleUploadedFile(
                "damage.png",
                content,
                content_type="image/png",
            )
        },
        format="multipart",
    )
    assert repeated_after_expiry.status_code == 400
    assert MediaAsset.objects.get(pk=intent["id"]).status == MediaAsset.Status.CLEAN

    downloaded = client.get(f"/api/v1/uploads/{intent['id']}/download/")
    assert downloaded.status_code == 200
    # The test client's streaming iterator closes the response when exhausted.
    assert b"".join(downloaded.streaming_content) == content

    outsider = User.objects.create_user(
        email="media-outsider@example.com",
        password="Strong-test-password-123",
    )
    client.force_authenticate(outsider)
    denied = client.get(f"/api/v1/uploads/{intent['id']}/download/")
    assert denied.status_code == 403
    assert MediaAsset.objects.get(pk=intent["id"]).owner == owner


def test_invalid_signature_and_wrong_purpose_are_rejected(media_client):
    client, _ = media_client
    content = b"%PDF-1.7\nsafe"
    intent = issue(
        client,
        name="evidence.pdf",
        content_type="application/pdf",
        content=content,
    )
    invalid = client.post(
        f"/api/v1/uploads/{intent['id']}/content/?token=invalid",
        {
            "file": SimpleUploadedFile(
                "evidence.pdf",
                content,
                content_type="application/pdf",
            )
        },
        format="multipart",
    )
    assert invalid.status_code == 403
    assert MediaAsset.objects.get(pk=intent["id"]).status == MediaAsset.Status.ISSUED

    wrong_type = client.post(
        "/api/v1/uploads/",
        {
            "purpose": "product_image",
            "original_name": "manual.pdf",
            "content_type": "application/pdf",
            "size": len(content),
        },
        format="json",
    )
    assert wrong_type.status_code == 400


def test_malware_and_spoofed_files_are_quarantined(media_client):
    client, _ = media_client
    infected_content = (
        b"%PDF-1.7\nX5O!P%@AP[4\\PZX54(P^)7CC)7}$"
        b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    )
    infected = issue(
        client,
        name="infected.pdf",
        content_type="application/pdf",
        content=infected_content,
    )
    rejected = client.post(
        backend_path(infected["upload_url"]),
        {
            "file": SimpleUploadedFile(
                "infected.pdf",
                infected_content,
                content_type="application/pdf",
            )
        },
        format="multipart",
    )
    assert rejected.status_code == 400
    asset = MediaAsset.objects.get(pk=infected["id"])
    assert asset.status == MediaAsset.Status.QUARANTINED
    assert asset.safe_error_code == "malware_detected"

    spoof_content = b"<script>alert(1)</script>"
    spoof = issue(
        client,
        name="spoof.png",
        content_type="image/png",
        content=spoof_content,
    )
    rejected = client.post(
        backend_path(spoof["upload_url"]),
        {
            "file": SimpleUploadedFile(
                "spoof.png",
                spoof_content,
                content_type="image/png",
            )
        },
        format="multipart",
    )
    assert rejected.status_code == 400
    asset = MediaAsset.objects.get(pk=spoof["id"])
    assert asset.status == MediaAsset.Status.QUARANTINED
    assert asset.safe_error_code == "invalid_file"


def test_custom_storage_uses_https_targets_and_remote_scan(
    media_client,
    monkeypatch,
    settings,
):
    client, _ = media_client
    settings.MEDIA_STORAGE_BACKEND = "custom_http"
    MediaStorageSettings.objects.update_or_create(
        pk=1, defaults={"default_backend": "custom_http"}
    )
    settings.MEDIA_STORAGE_SIGN_ENDPOINT = "https://storage.example.test/sign"
    settings.MEDIA_STORAGE_DOWNLOAD_ENDPOINT = "https://storage.example.test/download"
    settings.MEDIA_STORAGE_TOKEN_ENV_VAR = ""
    settings.MEDIA_SCANNER_ENDPOINT = "https://scanner.example.test/scan"
    settings.MEDIA_SCANNER_TOKEN_ENV_VAR = ""
    content = b"\x89PNG\r\n\x1a\nremote"

    def provider(url, payload, token_env_var, timeout):
        if url == settings.MEDIA_STORAGE_SIGN_ENDPOINT:
            return {
                "upload_url": "https://objects.example.test/signed-put",
                "upload_headers": {"x-upload-policy": "bounded"},
            }
        return {
            "clean": True,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "reference": "scanner-1",
        }

    monkeypatch.setattr("apps.common.media.post_provider_json", provider)
    intent = issue(
        client,
        name="remote.png",
        content_type="image/png",
        content=content,
    )
    assert intent["upload_url"] == "https://objects.example.test/signed-put"
    assert intent["upload_headers"] == {"x-upload-policy": "bounded"}
    assert intent["upload_method"] == "PUT"
    completed = client.post(
        f"/api/v1/uploads/{intent['id']}/complete/",
        {},
        format="json",
    )
    assert completed.status_code == 200, completed.json()
    assert completed.json()["data"]["status"] == MediaAsset.Status.CLEAN
    MediaAsset.objects.filter(pk=intent["id"]).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    repeated = client.post(
        f"/api/v1/uploads/{intent['id']}/complete/",
        {},
        format="json",
    )
    assert repeated.status_code == 400
    assert MediaAsset.objects.get(pk=intent["id"]).status == MediaAsset.Status.CLEAN


def test_remote_scanner_quarantines_and_rejects_infected_object(
    media_client,
    monkeypatch,
    settings,
):
    client, _ = media_client
    settings.MEDIA_STORAGE_BACKEND = "custom_http"
    MediaStorageSettings.objects.update_or_create(
        pk=1, defaults={"default_backend": "custom_http"}
    )
    settings.MEDIA_STORAGE_SIGN_ENDPOINT = "https://storage.example.test/sign"
    settings.MEDIA_SCANNER_ENDPOINT = "https://scanner.example.test/scan"
    settings.MEDIA_STORAGE_TOKEN_ENV_VAR = ""
    settings.MEDIA_SCANNER_TOKEN_ENV_VAR = ""
    content = b"\x89PNG\r\n\x1a\nremote-infected"

    def provider(url, payload, token_env_var, timeout):
        if url == settings.MEDIA_STORAGE_SIGN_ENDPOINT:
            return {"upload_url": "https://objects.example.test/signed-put"}
        return {
            "clean": False,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "reference": "scanner-infected",
        }

    monkeypatch.setattr("apps.common.media.post_provider_json", provider)
    intent = issue(
        client,
        name="infected-remote.png",
        content_type="image/png",
        content=content,
        purpose="product_image",
    )

    completed = client.post(
        f"/api/v1/uploads/{intent['id']}/complete/",
        {},
        format="json",
    )

    assert completed.status_code == 400
    asset = MediaAsset.objects.get(pk=intent["id"])
    assert asset.status == MediaAsset.Status.QUARANTINED
    assert asset.safe_error_code == "malware_detected"


def test_cleanup_expires_intents_and_deletes_old_unclaimed_objects(
    media_client,
    settings,
):
    client, _ = media_client
    settings.MEDIA_UNCLAIMED_RETENTION_SECONDS = 60
    content = b"\x89PNG\r\n\x1a\nold-unclaimed"
    intent = issue(
        client,
        name="old.png",
        content_type="image/png",
        content=content,
        purpose="product_image",
    )
    uploaded = client.post(
        backend_path(intent["upload_url"]),
        {
            "file": SimpleUploadedFile(
                "old.png",
                content,
                content_type="image/png",
            )
        },
        format="multipart",
    )
    assert uploaded.status_code == 200
    asset = MediaAsset.objects.get(pk=intent["id"])
    stored_path = settings.PRIVATE_MEDIA_ROOT / asset.storage_key
    assert stored_path.is_file()
    MediaAsset.objects.filter(pk=asset.pk).update(
        created_at=timezone.now() - timedelta(minutes=2)
    )
    stale_intent = issue(
        client,
        name="stale.pdf",
        content_type="application/pdf",
        content=b"%PDF-1.7\nstale",
    )
    MediaAsset.objects.filter(pk=stale_intent["id"]).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )

    call_command("cleanup_media_assets")

    assert not MediaAsset.objects.filter(pk=asset.pk).exists()
    assert not stored_path.exists()
    stale = MediaAsset.objects.get(pk=stale_intent["id"])
    assert stale.status == MediaAsset.Status.FAILED
    assert stale.safe_error_code == "upload_expired"
