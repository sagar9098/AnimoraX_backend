import io

import pytest
from PIL import Image
from rest_framework.test import APIClient

from apps.marketplace.ai_images import process_ai_images
from apps.marketplace.models import AIImageJob, AIUsage, IntegrationSettings
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


def test_image_queue_idempotency_quota_scan_apply_and_tenant_isolation(
    monkeypatch, settings, tmp_path
):
    data = build_order_setup()
    product = data["variants"][0].product
    product.status = "draft"
    product.save(update_fields=("status",))
    settings.PRIVATE_MEDIA_ROOT = tmp_path
    settings.MEDIA_SCANNER_BACKEND = "signature"
    config, _ = IntegrationSettings.objects.get_or_create(pk=1)
    config.ai_images_enabled = True
    config.ai_image_daily_limit = 1
    config.save()
    monkeypatch.setenv(config.ai_key_env_var, "test-key-never-used")
    generated = io.BytesIO()
    Image.new("RGB", (64, 64), (30, 60, 90)).save(generated, format="WEBP")
    calls = []

    def fake_generate(job):
        calls.append(job.pk)
        return generated.getvalue()

    monkeypatch.setattr(
        "apps.marketplace.ai_images.generate_image_bytes", fake_generate
    )
    client = APIClient()
    client.force_authenticate(product.seller)
    url = "/api/v1/seller/marketplace/ai-images/"
    payload = {
        "product": str(product.pk),
        "prompt": "Minimal product illustration",
        "idempotency_key": "image-once",
    }
    response = client.post(url, payload, format="json")
    assert response.status_code == 202, response.data
    assert client.post(url, payload, format="json").status_code == 200
    assert AIUsage.objects.count() == 1
    assert (
        client.post(
            url, {**payload, "idempotency_key": "image-twice"}, format="json"
        ).status_code
        == 400
    )
    assert process_ai_images(10) == 1
    assert process_ai_images(10) == 0
    assert len(calls) == 1
    job = AIImageJob.objects.get()
    assert job.asset.status == "clean"
    response = client.post(url + str(job.pk) + "/apply/", {}, format="json")
    assert response.status_code == 201, response.data
    assert (
        client.post(url + str(job.pk) + "/apply/", {}, format="json").status_code == 200
    )
    client.force_authenticate(data["sellers"][1])
    assert client.get(url + str(job.pk) + "/").status_code == 404


def test_generation_failure_is_terminal_and_does_not_publish(monkeypatch):
    data = build_order_setup()
    product = data["variants"][0].product
    config, _ = IntegrationSettings.objects.get_or_create(pk=1)
    config.ai_images_enabled = True
    config.save()
    monkeypatch.setenv(config.ai_key_env_var, "test-key-never-used")
    client = APIClient()
    client.force_authenticate(product.seller)
    response = client.post(
        "/api/v1/seller/marketplace/ai-images/",
        {
            "product": str(product.pk),
            "prompt": "Sample image direction",
            "idempotency_key": "image-failure",
        },
        format="json",
    )
    assert response.status_code == 202

    def fail(job):
        raise ValueError("provider failed")

    monkeypatch.setattr("apps.marketplace.ai_images.generate_image_bytes", fail)
    assert process_ai_images() == 0
    job = AIImageJob.objects.get()
    assert job.status == "failed" and not job.asset_id
    assert process_ai_images() == 0
    product.refresh_from_db()
    assert product.status == "approved"
