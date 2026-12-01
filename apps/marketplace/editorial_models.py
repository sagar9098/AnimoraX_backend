from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models

from .models import Record

LOCALE_VALIDATOR = RegexValidator(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})?$")


class BlogCategory(Record):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=120, unique=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class ContentRevision(Record):
    page = models.ForeignKey(
        "marketplace.ContentPage", on_delete=models.PROTECT, related_name="revisions"
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    snapshot = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("page", "version"), name="content_page_revision_unique"
            )
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError("Editorial revisions are immutable.")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.page_id} v{self.version}"


class ProductTranslation(Record):
    product = models.ForeignKey(
        "products.Product", on_delete=models.CASCADE, related_name="translations"
    )
    locale = models.CharField(max_length=20, validators=[LOCALE_VALIDATOR])
    name = models.CharField(max_length=255)
    short_description = models.CharField(max_length=500, blank=True)
    description = models.TextField(blank=True)
    seo_title = models.CharField(max_length=255, blank=True)
    seo_description = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("product", "locale"), name="product_locale_translation_unique"
            )
        ]

    def __str__(self):
        return f"{self.product_id} {self.locale}"


class ContentTranslation(Record):
    draft_data = models.JSONField(default=dict, blank=True)
    draft_publish_at = models.DateTimeField(null=True, blank=True)
    page = models.ForeignKey(
        "marketplace.ContentPage", on_delete=models.CASCADE, related_name="translations"
    )
    locale = models.CharField(max_length=20, validators=[LOCALE_VALIDATOR])
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    excerpt = models.CharField(max_length=500, blank=True)
    seo_title = models.CharField(max_length=200, blank=True)
    seo_description = models.CharField(max_length=320, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("page", "locale"), name="content_locale_translation_unique"
            )
        ]

    def __str__(self):
        return f"{self.page_id} {self.locale}"
