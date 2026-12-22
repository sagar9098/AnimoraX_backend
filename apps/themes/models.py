import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class Theme(models.Model):
    class Accessibility(models.TextChoices):
        PASSED = "passed", "Passed"
        REVIEW = "review", "Needs review"
        FAILED = "failed", "Failed"

    class Performance(models.TextChoices):
        LIGHT = "light", "Light"
        BALANCED = "balanced", "Balanced"
        RICH = "rich", "Rich"

    class Motion(models.TextChoices):
        QUIET = "quiet", "Quiet"
        BALANCED = "balanced", "Balanced"
        EXPRESSIVE = "expressive", "Expressive"
        SPATIAL = "spatial", "Spatial"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    slug = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    is_builtin = models.BooleanField(default=False)
    is_enabled = models.BooleanField(default=True)
    supports_dark_mode = models.BooleanField(default=True)
    accessibility_status = models.CharField(
        max_length=16,
        choices=Accessibility.choices,
        default=Accessibility.REVIEW,
    )
    performance_level = models.CharField(
        max_length=16,
        choices=Performance.choices,
        default=Performance.BALANCED,
    )
    motion_profile = models.CharField(
        max_length=16,
        choices=Motion.choices,
        default=Motion.BALANCED,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name

    def delete(self, *args, **kwargs):
        if self.is_builtin:
            raise TypeError("Built-in themes cannot be deleted.")
        super().delete(*args, **kwargs)


class ThemeVersion(models.Model):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    theme = models.ForeignKey(Theme, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    tokens = models.JSONField(default=dict)
    component_styles = models.JSONField(default=dict)
    composition_rules = models.JSONField(default=dict)
    fallback_tokens = models.JSONField(default=dict, blank=True)
    source_version = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="derived_versions",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="theme_versions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("theme__name", "-number")
        constraints = [
            models.UniqueConstraint(
                fields=("theme", "number"), name="theme_version_number_uniq"
            )
        ]

    def __str__(self):
        return f"{self.theme.slug}@{self.number}"

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).first()
            if previous and previous.state != self.State.DRAFT:
                immutable_fields = (
                    "theme_id",
                    "number",
                    "tokens",
                    "component_styles",
                    "composition_rules",
                    "fallback_tokens",
                    "source_version_id",
                )
                if any(
                    getattr(previous, field) != getattr(self, field)
                    for field in immutable_fields
                ):
                    raise TypeError("Published theme versions are immutable.")
        super().save(*args, **kwargs)


THEME_VERSION_STATE_CHOICES = ThemeVersion.State.choices


class ThemeTokenOverride(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(
        ThemeVersion, on_delete=models.CASCADE, related_name="token_overrides"
    )
    category = models.SlugField(max_length=64)
    token = models.CharField(max_length=80)
    value = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("category", "token")
        constraints = [
            models.UniqueConstraint(
                fields=("version", "category", "token"),
                name="theme_token_override_uniq",
            )
        ]

    def clean(self):
        super().clean()
        if self.version_id and self.version.state != ThemeVersion.State.DRAFT:
            raise ValidationError(
                {"version": "Only draft versions accept token overrides."}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class ThemeAssignment(models.Model):
    class Scope(models.TextChoices):
        GLOBAL = "global", "Global"
        CUSTOMER_WEBSITE = "customer_website", "Customer website"
        CUSTOMER_APP = "customer_app", "Customer mobile app"
        SELLER_APP = "seller_app", "Seller mobile app"
        SELLER_STOREFRONT = "seller_storefront", "Seller storefront"
        SELLER_PANEL = "seller_panel", "Seller web panel"
        ADMIN_PANEL = "admin_panel", "Admin panel"
        CAMPAIGN = "campaign", "Campaign"
        LANDING_PAGE = "landing_page", "Landing page"

    class State(models.TextChoices):
        ACTIVE = "active", "Active"
        SCHEDULED = "scheduled", "Scheduled"
        INACTIVE = "inactive", "Inactive"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope = models.CharField(max_length=24, choices=Scope.choices)
    target_id = models.CharField(max_length=120, blank=True)
    version = models.ForeignKey(
        ThemeVersion, on_delete=models.PROTECT, related_name="assignments"
    )
    state = models.CharField(max_length=16, choices=State.choices, default=State.ACTIVE)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    priority = models.IntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="theme_assignments_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("scope", "target_id", "-starts_at", "-priority")
        constraints = [
            models.UniqueConstraint(
                fields=("scope", "target_id"),
                condition=Q(state="active"),
                name="theme_active_scope_target_uniq",
            )
        ]
        indexes = [
            models.Index(
                fields=("scope", "target_id", "state", "starts_at"),
                name="theme_assignment_lookup_idx",
            )
        ]

    def clean(self):
        super().clean()
        targeted = {
            self.Scope.SELLER_STOREFRONT,
            self.Scope.CAMPAIGN,
            self.Scope.LANDING_PAGE,
        }
        if self.version_id:
            allowed = self.version.composition_rules.get("allowedScopes")
            if allowed and self.scope not in allowed:
                raise ValidationError({"scope": "This theme is restricted to its supported panels."})
        if self.scope in targeted and not self.target_id:
            raise ValidationError({"target_id": "This scope requires a target."})
        if self.scope not in targeted and self.target_id:
            raise ValidationError(
                {"target_id": "Application and global scopes have no target."}
            )
        if self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "End time must follow start time."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


THEME_ASSIGNMENT_STATE_CHOICES = ThemeAssignment.State.choices


class ThemePreviewSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(
        ThemeVersion, on_delete=models.CASCADE, related_name="preview_sessions"
    )
    mode = models.CharField(
        max_length=8,
        choices=(("light", "Light"), ("dark", "Dark")),
        default="light",
    )
    overrides = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="theme_preview_sessions",
    )
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)


class ThemePublication(models.Model):
    class Action(models.TextChoices):
        PUBLISH = "publish", "Publish"
        SCHEDULE = "schedule", "Schedule"
        ROLLBACK = "rollback", "Rollback"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    assignment = models.ForeignKey(
        ThemeAssignment, on_delete=models.PROTECT, related_name="publications"
    )
    version = models.ForeignKey(
        ThemeVersion, on_delete=models.PROTECT, related_name="publications"
    )
    previous_version = models.ForeignKey(
        ThemeVersion,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="replacement_publications",
    )
    action = models.CharField(max_length=16, choices=Action.choices)
    effective_at = models.DateTimeField()
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="theme_publications",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Theme publications are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Theme publications are immutable.")
