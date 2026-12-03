import re

from django.db import transaction
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers

from .api import AdminResource
from .models import (
    BlogCategory,
    ContentPage,
    ContentRevision,
    ContentTranslation,
    ProductTranslation,
)
from .serializers import ContentPageSerializer

DRAFT_FIELDS = (
    "title",
    "body",
    "excerpt",
    "image_url",
    "seo_title",
    "seo_description",
    "category",
    "writer_name",
)


def request_locale(request):
    if not request:
        return ""
    locale = (
        request.query_params.get("locale", request.headers.get("Accept-Language", ""))
        .split(",")[0]
        .split(";")[0]
        .strip()
        .casefold()
    )
    return locale if re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})?", locale) else ""


def translated_fields(instance, request, fields):
    locale = request_locale(request)
    if not locale:
        return {}
    translated = next(
        (entry for entry in instance.translations.all() if entry.locale == locale), None
    )
    return (
        {
            field: getattr(translated, field)
            for field in fields
            if getattr(translated, field, "")
        }
        if translated
        else {}
    )


class PublicContentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentPage
        exclude = ("draft_data", "draft_updated_at")

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data.update(
            translated_fields(
                instance,
                self.context.get("request"),
                ("title", "body", "excerpt", "seo_title", "seo_description"),
            )
        )
        return data


class DraftSerializer(serializers.Serializer):
    base_updated_at = serializers.DateTimeField(required=False)
    title = serializers.CharField(max_length=200)
    body = serializers.CharField(max_length=100000)
    excerpt = serializers.CharField(max_length=500, required=False, allow_blank=True)
    image_url = serializers.URLField(required=False, allow_blank=True)
    seo_title = serializers.CharField(max_length=200, required=False, allow_blank=True)
    seo_description = serializers.CharField(
        max_length=320, required=False, allow_blank=True
    )
    category = serializers.CharField(max_length=100, required=False, allow_blank=True)
    writer_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True
    )


class EditorialViewSet(AdminResource):
    queryset = ContentPage.objects.all()
    serializer_class = ContentPageSerializer
    search_fields = ("title", "slug")

    @action(
        detail=True,
        methods=("post",),
        url_path="save-draft",
        serializer_class=DraftSerializer,
    )
    @transaction.atomic
    def save_draft(self, request, pk=None, **kwargs):
        page = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        serializer = DraftSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        base = data.pop("base_updated_at", None)
        if base and base != page.updated_at:
            raise ValidationError(
                "This page changed. Reload it before saving another draft."
            )
        page.draft_data = data
        page.draft_updated_at = timezone.now()
        page.save(update_fields=("draft_data", "draft_updated_at", "updated_at"))
        return Response(ContentPageSerializer(page).data)

    @action(detail=True, methods=("post",), url_path="publish-draft")
    @transaction.atomic
    def publish_draft(self, request, pk=None, **kwargs):
        class PublishSerializer(serializers.Serializer):
            base_updated_at = serializers.DateTimeField()

        serializer = PublishSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        page = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        if serializer.validated_data["base_updated_at"] != page.updated_at:
            raise ValidationError("The draft changed. Reload it before publishing.")
        if not page.draft_data:
            raise ValidationError("Save a draft first.")
        draft = DraftSerializer(data=page.draft_data)
        draft.is_valid(raise_exception=True)
        ContentRevision.objects.create(
            page=page,
            actor=request.user,
            version=page.revisions.count() + 1,
            snapshot={field: getattr(page, field) for field in DRAFT_FIELDS},
        )
        for field, value in draft.validated_data.items():
            setattr(page, field, value)
        page.published = True
        page.publish_at = timezone.now()
        page.draft_data = {}
        page.save()
        return Response(ContentPageSerializer(page).data)

    @action(detail=True, methods=("get",))
    def revisions(self, request, pk=None, **kwargs):
        return Response(
            list(
                self.get_object()
                .revisions.order_by("-version")
                .values("id", "version", "snapshot", "created_at")[:50]
            )
        )


class ProductTranslationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductTranslation
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        product = attrs.get("product", getattr(self.instance, "product", None))
        request = self.context["request"]
        if (
            product
            and product.seller_id != request.user.pk
            and not IsAdmin().has_permission(request, self.context["view"])
        ):
            raise PermissionDenied("Choose a product from your own store.")
        if self.instance and product.pk != self.instance.product_id:
            raise ValidationError("A translation cannot move to a different product.")
        return attrs


class ProductTranslationViewSet(AdminResource):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = ProductTranslationSerializer
    search_fields = ("product__name", "locale", "name")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return ProductTranslation.objects.none()
        qs = ProductTranslation.objects.select_related("product")
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(product__seller=self.request.user)
        )


class ContentTranslationDraftSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200, required=False)
    body = serializers.CharField(max_length=100000, required=False, allow_blank=True)
    excerpt = serializers.CharField(max_length=500, required=False, allow_blank=True)
    seo_title = serializers.CharField(max_length=200, required=False, allow_blank=True)
    seo_description = serializers.CharField(
        max_length=320, required=False, allow_blank=True
    )


class ContentTranslationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentTranslation
        fields = "__all__"
        read_only_fields = (
            "draft_data",
            "draft_publish_at",
            "created_at",
            "updated_at",
        )


class ContentTranslationViewSet(AdminResource):
    queryset = ContentTranslation.objects.all()
    serializer_class = ContentTranslationSerializer
    search_fields = ("title", "locale")

    @action(detail=True, methods=("post",), url_path="save-draft")
    @transaction.atomic
    def save_draft(self, request, pk=None, **kwargs):
        class ScheduleSerializer(ContentTranslationDraftSerializer):
            publish_at = serializers.DateTimeField(required=False, allow_null=True)
            base_updated_at = serializers.DateTimeField()

        form = ScheduleSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        data = dict(form.validated_data)
        if data.pop("base_updated_at") != row.updated_at:
            raise ValidationError("The translation changed. Reload it first.")
        row.draft_publish_at = data.pop("publish_at", None)
        if row.draft_publish_at and row.draft_publish_at <= timezone.now():
            raise ValidationError("Choose a future publication time.")
        if not data:
            raise ValidationError("Supply translated draft fields.")
        row.draft_data = data
        row.save(update_fields=("draft_data", "draft_publish_at", "updated_at"))
        return Response(self.get_serializer(row).data)

    @action(detail=True, methods=("post",), url_path="publish-draft")
    @transaction.atomic
    def publish_draft(self, request, pk=None, **kwargs):
        class PublishSerializer(serializers.Serializer):
            base_updated_at = serializers.DateTimeField()

        form = PublishSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        if form.validated_data["base_updated_at"] != row.updated_at:
            raise ValidationError("The translation changed. Reload it first.")
        publish_translation(row)
        return Response(self.get_serializer(row).data)


def publish_translation(row):
    if not row.draft_data:
        raise ValidationError("Save a translated draft first.")
    form = ContentTranslationDraftSerializer(data=row.draft_data)
    form.is_valid(raise_exception=True)
    for field, value in form.validated_data.items():
        setattr(row, field, value)
    row.draft_data = {}
    row.draft_publish_at = None
    row.save()


def publish_due_translations(limit=100):
    count = 0
    ids = (
        ContentTranslation.objects.filter(draft_publish_at__lte=timezone.now())
        .order_by("draft_publish_at")
        .values_list("pk", flat=True)[:limit]
    )
    for pk in list(ids):
        with transaction.atomic():
            row = ContentTranslation.objects.select_for_update().get(pk=pk)
            if row.draft_publish_at and row.draft_publish_at <= timezone.now():
                publish_translation(row)
                count += 1
    return count


class BlogCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = BlogCategory
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")


class BlogCategoryViewSet(AdminResource):
    queryset = BlogCategory.objects.all()
    serializer_class = BlogCategorySerializer
    search_fields = ("name", "slug")
