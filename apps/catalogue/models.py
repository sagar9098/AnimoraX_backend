import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TaxCategory(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=64)
    description = models.TextField(blank=True)
    rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=(MinValueValidator(0), MaxValueValidator(100)),
    )
    hsn_code = models.CharField(
        "HSN/SAC code",
        max_length=16,
        blank=True,
        help_text="Printed on GST invoices for products in this tax category.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="cat_tax_name_ci_uniq",
            ),
            models.UniqueConstraint(
                Lower("code"),
                name="cat_tax_code_ci_uniq",
            ),
            models.CheckConstraint(
                condition=Q(rate__gte=0) & Q(rate__lte=100),
                name="cat_tax_rate_valid",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.rate}%)"


class TaxRule(TimeStampedModel):
    """Override a tax category's rate for a destination and/or time window.

    The most specific active rule wins: country + state, then country, then
    a rule with no location. Without a matching rule the category rate
    applies. Admins can change rates without code changes or deployments.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tax_category = models.ForeignKey(
        TaxCategory, on_delete=models.CASCADE, related_name="rules"
    )
    country_code = models.CharField(
        max_length=2, blank=True, help_text="ISO country code; blank = any."
    )
    state = models.CharField(
        max_length=120, blank=True, help_text="State/region name; blank = any."
    )
    rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=(MinValueValidator(0), MaxValueValidator(100)),
    )
    valid_from = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("tax_category__name", "country_code", "state", "-valid_from")
        constraints = [
            models.CheckConstraint(
                condition=Q(rate__gte=0) & Q(rate__lte=100),
                name="cat_tax_rule_rate_valid",
            ),
            models.CheckConstraint(
                condition=Q(valid_until__isnull=True)
                | Q(valid_from__isnull=True)
                | Q(valid_until__gte=models.F("valid_from")),
                name="cat_tax_rule_window_valid",
            ),
        ]

    def save(self, *args, **kwargs):
        self.country_code = (self.country_code or "").strip().upper()
        self.state = (self.state or "").strip()
        super().save(*args, **kwargs)

    def __str__(self):
        where = " / ".join(filter(None, (self.country_code, self.state))) or "anywhere"
        return f"{self.tax_category.name}: {self.rate}% ({where})"


class ReturnPolicy(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=64)
    description = models.TextField(blank=True)
    return_window_days = models.PositiveSmallIntegerField(default=0)
    refund_allowed = models.BooleanField(default=True)
    replacement_allowed = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "return policies"
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="cat_return_name_ci_uniq",
            ),
            models.UniqueConstraint(
                Lower("code"),
                name="cat_return_code_ci_uniq",
            ),
        ]

    def __str__(self):
        return self.name


class Category(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=180)
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        related_name="children",
        null=True,
        blank=True,
    )
    description = models.TextField(blank=True)
    image_url = models.URLField(max_length=500, blank=True)
    banner_url = models.URLField(max_length=500, blank=True)
    icon_url = models.URLField(max_length=500, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    seo_title = models.CharField(max_length=255, blank=True)
    seo_description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    commission_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=(MinValueValidator(0), MaxValueValidator(100)),
    )
    tax_category = models.ForeignKey(
        TaxCategory,
        on_delete=models.PROTECT,
        related_name="categories",
        null=True,
        blank=True,
    )
    return_policy = models.ForeignKey(
        ReturnPolicy,
        on_delete=models.PROTECT,
        related_name="categories",
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name_plural = "categories"
        ordering = ("sort_order", "name")
        constraints = [
            models.UniqueConstraint(
                Lower("slug"),
                name="cat_category_slug_ci_uniq",
            ),
            models.CheckConstraint(
                condition=~Q(parent=F("id")),
                name="cat_category_not_self",
            ),
            models.CheckConstraint(
                condition=Q(commission_rate__gte=0) & Q(commission_rate__lte=100),
                name="cat_commission_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("parent", "is_active", "sort_order"),
                name="cat_parent_active_order_idx",
            ),
            models.Index(
                fields=("is_active", "sort_order"),
                name="cat_active_order_idx",
            ),
        ]

    def clean(self):
        super().clean()
        if self.parent_id is None:
            return
        if self.parent_id == self.id:
            raise ValidationError({"parent": "A category cannot be its own parent."})

        ancestor = self.parent
        visited_ids = {self.id}
        while ancestor is not None:
            if ancestor.id in visited_ids:
                raise ValidationError(
                    {"parent": "Category parent relationships cannot form a cycle."}
                )
            visited_ids.add(ancestor.id)
            ancestor = ancestor.parent

    def __str__(self):
        return self.name


class Brand(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=150)
    description = models.TextField(blank=True)
    logo_url = models.URLField(max_length=500, blank=True)
    website_url = models.URLField(max_length=500, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("sort_order", "name")
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="cat_brand_name_ci_uniq",
            ),
            models.UniqueConstraint(
                Lower("slug"),
                name="cat_brand_slug_ci_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("is_active", "sort_order"),
                name="cat_brand_active_order_idx",
            )
        ]

    def __str__(self):
        return self.name


class Unit(TimeStampedModel):
    class UnitType(models.TextChoices):
        COUNT = "count", "Count"
        WEIGHT = "weight", "Weight"
        VOLUME = "volume", "Volume"
        LENGTH = "length", "Length"
        AREA = "area", "Area"
        CUSTOM = "custom", "Custom"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=50)
    symbol = models.CharField(max_length=20)
    unit_type = models.CharField(max_length=16, choices=UnitType.choices)
    allows_decimal = models.BooleanField(default=False)
    decimal_precision = models.PositiveSmallIntegerField(
        default=0,
        validators=(MaxValueValidator(6),),
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("unit_type", "name")
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="cat_unit_name_ci_uniq",
            ),
            models.UniqueConstraint(
                Lower("code"),
                name="cat_unit_code_ci_uniq",
            ),
            models.CheckConstraint(
                condition=Q(decimal_precision__lte=6),
                name="cat_unit_precision_valid",
            ),
            models.CheckConstraint(
                condition=Q(allows_decimal=True) | Q(decimal_precision=0),
                name="cat_unit_decimal_consistent",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.symbol})"


class Attribute(TimeStampedModel):
    class DataType(models.TextChoices):
        TEXT = "text", "Text"
        NUMBER = "number", "Number"
        DECIMAL = "decimal", "Decimal"
        BOOLEAN = "boolean", "Boolean"
        DATE = "date", "Date"
        DROPDOWN = "dropdown", "Dropdown"
        MULTI_SELECT = "multi_select", "Multi-select"
        RADIO = "radio", "Radio"
        CHECKBOX = "checkbox", "Checkbox"
        COLOUR = "colour", "Colour"
        SIZE = "size", "Size"
        IMAGE = "image", "Image"
        RANGE = "range", "Range"
        UNIT = "unit", "Unit"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=80)
    data_type = models.CharField(max_length=20, choices=DataType.choices)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="cat_attr_name_ci_uniq",
            ),
            models.UniqueConstraint(
                Lower("code"),
                name="cat_attr_code_ci_uniq",
            ),
        ]

    def __str__(self):
        return self.name


class AttributeValue(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    attribute = models.ForeignKey(
        Attribute,
        on_delete=models.CASCADE,
        related_name="values",
    )
    value = models.CharField(max_length=255)
    label = models.CharField(max_length=255, blank=True)
    colour_code = models.CharField(max_length=20, blank=True)
    image_url = models.URLField(max_length=500, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("sort_order", "value")
        constraints = [
            models.UniqueConstraint(
                F("attribute"),
                Lower("value"),
                name="cat_attr_value_ci_uniq",
            )
        ]
        indexes = [
            models.Index(
                fields=("attribute", "is_active", "sort_order"),
                name="cat_attr_value_order_idx",
            )
        ]

    def __str__(self):
        return self.label or self.value


class CategoryAttribute(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    category = models.ForeignKey(
        Category,
        on_delete=models.CASCADE,
        related_name="attribute_assignments",
    )
    attribute = models.ForeignKey(
        Attribute,
        on_delete=models.PROTECT,
        related_name="category_assignments",
    )
    unit = models.ForeignKey(
        Unit,
        on_delete=models.PROTECT,
        related_name="category_attributes",
        null=True,
        blank=True,
    )
    sort_order = models.PositiveIntegerField(default=0)
    is_required = models.BooleanField(default=False)
    is_searchable = models.BooleanField(default=False)
    is_filterable = models.BooleanField(default=False)
    is_comparable = models.BooleanField(default=False)
    is_variant = models.BooleanField(default=False)
    show_in_specifications = models.BooleanField(default=True)

    class Meta:
        ordering = ("sort_order", "attribute__name")
        constraints = [
            models.UniqueConstraint(
                fields=("category", "attribute"),
                name="cat_category_attr_uniq",
            )
        ]
        indexes = [
            models.Index(
                fields=("category", "sort_order"),
                name="cat_category_attr_order_idx",
            )
        ]

    def __str__(self):
        return f"{self.category} — {self.attribute}"


class CatalogueAuditEvent(models.Model):
    class Action(models.TextChoices):
        CREATE = "create", "Create"
        UPDATE = "update", "Update"
        DEACTIVATE = "deactivate", "Deactivate"
        DELETE = "delete", "Delete"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="catalogue_audit_events",
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=16, choices=Action.choices)
    entity_type = models.CharField(max_length=64)
    entity_id = models.UUIDField()
    entity_label = models.CharField(max_length=255)
    changes = models.JSONField(default=dict)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("entity_type", "entity_id", "created_at"),
                name="cat_audit_entity_time_idx",
            ),
            models.Index(
                fields=("actor", "created_at"),
                name="cat_audit_actor_time_idx",
            ),
        ]

    def __str__(self):
        return f"{self.entity_type} {self.action} by {self.actor_id}"
