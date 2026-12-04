import base64
import io
import json
import os
from datetime import timedelta
from urllib.request import Request
from apps.common.db_locks import row_lock_options
from apps.common.outbound import urlopen

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone
from PIL import Image
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers
from apps.common.media import (
    accept_local_upload,
    claim_media_assets,
    create_media_asset,
    upload_token,
)
from apps.products.models import Product, ProductImage

from .ai import AIThrottle, integration_settings
from .ai_history import ai_identity
from .api import EnvelopeMixin
from .models import AIImageJob, AIUsage, IntegrationSettings


class AIImageSerializer(serializers.ModelSerializer):
    idempotency_key = serializers.CharField(max_length=100)
    preview_url = serializers.SerializerMethodField()

    class Meta:
        model = AIImageJob
        exclude = ("owner", "usage")
        read_only_fields = (
            "model",
            "status",
            "asset",
            "applied_image",
            "safe_error",
            "started_at",
            "created_at",
            "updated_at",
        )

    def get_preview_url(self, job) -> str:
        return f"/api/backend/uploads/{job.asset_id}/download/" if job.asset_id else ""

    def validate_product(self, product):
        request = self.context["request"]
        if product.seller_id != request.user.pk and not IsAdmin().has_permission(
            request, self.context["view"]
        ):
            raise PermissionDenied("Choose your own product.")
        return product


class AIImageJobViewSet(
    EnvelopeMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    GenericViewSet,
):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = AIImageSerializer
    throttle_classes = (AIThrottle,)

    def get_queryset(self):
        return (
            AIImageJob.objects.none()
            if getattr(self, "swagger_fake_view", False)
            else AIImageJob.objects.filter(owner=self.request.user).select_related(
                "asset"
            )
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with transaction.atomic():
            config = integration_settings()
            config = IntegrationSettings.objects.select_for_update().get(pk=config.pk)
            if (
                not config.ai_images_enabled
                or not config.ai_image_model
                or not os.environ.get(config.ai_key_env_var)
            ):
                raise ValidationError(
                    "AI image generation is not configured or enabled."
                )
            existing = AIImageJob.objects.filter(
                idempotency_key=data["idempotency_key"]
            ).first()
            if existing:
                if (
                    existing.owner_id != request.user.pk
                    or existing.product_id != data["product"].pk
                    or existing.prompt != data["prompt"]
                ):
                    raise ValidationError("This image request key was already used.")
                return Response(self.get_serializer(existing).data, status=200)
            identity = ai_identity(request)
            now = timezone.now()
            day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            if (
                AIUsage.objects.filter(
                    identity_hash=identity, section="product_image", created_at__gte=day
                )
                .exclude(status="failed")
                .count()
                >= config.ai_image_daily_limit
            ):
                raise ValidationError("Your daily image allowance has been reached.")
            usage = AIUsage.objects.create(
                user=request.user,
                identity_hash=identity,
                section="product_image",
                model=config.ai_image_model,
            )
            job = serializer.save(
                owner=request.user, model=config.ai_image_model, usage=usage
            )
        return Response(self.get_serializer(job).data, status=202)

    @action(detail=True, methods=("post",))
    @transaction.atomic
    def apply(self, request, pk=None, **kwargs):
        class ApplySerializer(serializers.Serializer):
            alt_text = serializers.CharField(
                max_length=255, required=False, allow_blank=True
            )

        form = ApplySerializer(data=request.data)
        form.is_valid(raise_exception=True)
        job = AIImageJob.objects.select_for_update().get(pk=self.get_object().pk)
        if job.applied_image_id:
            return Response({"image": job.applied_image_id})
        if job.status != "completed" or not job.asset_id or job.asset.status != "clean":
            raise ValidationError("Wait for a scanned image before applying it.")
        product = Product.objects.select_for_update().get(pk=job.product_id)
        if product.status not in {"draft", "rejected"}:
            raise ValidationError(
                "Generated images can be applied only to draft or rejected "
                "products for review."
            )
        claim_media_assets(
            owner=request.user,
            asset_ids=[job.asset_id],
            purpose="product_image",
            claim_type="product_image",
            claim_id=product.pk,
        )
        image = ProductImage.objects.create(
            product=product,
            asset=job.asset,
            image_url=f"/api/backend/uploads/{job.asset_id}/download/",
            alt_text=form.validated_data.get("alt_text", product.name),
            is_primary=not product.images.exists(),
        )
        job.applied_image = image
        job.save(update_fields=("applied_image", "updated_at"))
        return Response({"image": image.pk}, status=201)


def generate_image_bytes(job):
    config = integration_settings()
    key = os.getenv(config.ai_key_env_var, "")
    if not config.ai_images_enabled or not key or not job.owner.is_active:
        raise ValueError("image_generation_unavailable")
    payload = {
        "model": job.model,
        "prompt": (
            "Create an ecommerce product illustration using only these "
            "supplied facts. Do not invent certifications, logos, "
            "specifications or packaging claims. "
        )
        + job.prompt,
        "n": 1,
        "size": "1024x1024",
        "quality": "low",
        "output_format": "webp",
        "safety_identifier": job.usage.identity_hash,
    }
    request = Request(
        "https://api.openai.com/v1/images/generations",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=120) as response:
        body = response.read(24 * 1024 * 1024 + 1)
    if len(body) > 24 * 1024 * 1024:
        raise ValueError("image_response_too_large")
    output = json.loads(body)
    raw = base64.b64decode(output["data"][0]["b64_json"], validate=True)
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("image_too_large")
    with Image.open(io.BytesIO(raw)) as source:
        if source.width * source.height > 4_000_000 or source.format not in {
            "PNG",
            "JPEG",
            "WEBP",
        }:
            raise ValueError("invalid_image")
        source.load()
        clean = io.BytesIO()
        source.convert("RGB").save(clean, format="WEBP", quality=90)
    return clean.getvalue()


def process_ai_images(limit=10):
    # A stale call is marked failed rather than automatically replayed: the
    # provider may already have billed it. Operators can create a new request.
    stale = AIImageJob.objects.filter(
        status="processing", started_at__lt=timezone.now() - timedelta(minutes=10)
    )
    AIUsage.objects.filter(aiimagejob__in=stale).update(
        status="failed", safe_error="worker_interrupted"
    )
    stale.update(status="failed", safe_error="worker_interrupted")
    completed = 0
    for _ in range(limit):
        with transaction.atomic():
            job = (
                AIImageJob.objects.select_for_update(**row_lock_options())
                .filter(status="queued")
                .select_related("owner", "usage")
                .order_by("created_at")
                .first()
            )
            if not job:
                break
            job.status = "processing"
            job.started_at = timezone.now()
            job.save(update_fields=("status", "started_at", "updated_at"))
        try:
            data = generate_image_bytes(job)
            asset = create_media_asset(
                owner=job.owner,
                purpose="product_image",
                original_name=f"generated-{job.pk}.webp",
                content_type="image/webp",
                size=len(data),
            )
            asset = accept_local_upload(
                asset_id=asset.pk,
                token=upload_token(asset),
                upload=SimpleUploadedFile(
                    asset.original_name, data, content_type="image/webp"
                ),
            )
            AIImageJob.objects.filter(pk=job.pk).update(
                status="completed", asset=asset, safe_error=""
            )
            AIUsage.objects.filter(pk=job.usage_id).update(status="completed")
            completed += 1
        except Exception:
            AIImageJob.objects.filter(pk=job.pk).update(
                status="failed", safe_error="generation_failed"
            )
            AIUsage.objects.filter(pk=job.usage_id).update(
                status="failed", safe_error="generation_failed"
            )
    return completed
