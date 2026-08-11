import re
import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

SENSITIVE_CONFIGURATION_KEYS = {
    "api_key",
    "api_token",
    "auth_token",
    "password",
    "secret",
    "token",
}
ENVIRONMENT_VARIABLE_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,127}$")


class OTPProvider(models.Model):
    class VerificationMode(models.TextChoices):
        PLATFORM = "platform", "Platform managed"
        PROVIDER = "provider", "Provider managed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=50, unique=True)
    adapter_code = models.SlugField(max_length=64)
    verification_mode = models.CharField(
        max_length=16,
        choices=VerificationMode.choices,
        default=VerificationMode.PLATFORM,
    )
    is_active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    priority = models.PositiveSmallIntegerField(default=100)
    country_codes = models.JSONField(default=list, blank=True)
    credential_env_var = models.CharField(max_length=128, blank=True)
    configuration = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-is_default", "priority", "name")
        constraints = [
            models.UniqueConstraint(
                fields=("is_default",),
                condition=Q(is_default=True),
                name="accounts_one_default_otp_provider",
            ),
            models.CheckConstraint(
                condition=Q(is_default=False) | Q(is_active=True),
                name="accounts_default_otp_provider_active",
            ),
        ]
        indexes = [
            models.Index(
                fields=("is_active", "priority"),
                name="acct_otp_provider_prio_idx",
            ),
        ]

    def clean(self):
        super().clean()

        if self.is_default and not self.is_active:
            raise ValidationError(
                {"is_active": "The default OTP provider must be active."}
            )

        sensitive_keys = {
            str(key).casefold() for key in self.configuration
        } & SENSITIVE_CONFIGURATION_KEYS
        if sensitive_keys:
            raise ValidationError(
                {
                    "configuration": (
                        "Store provider secrets in environment variables, "
                        "not provider configuration."
                    )
                }
            )

        if self.credential_env_var and not ENVIRONMENT_VARIABLE_NAME.fullmatch(
            self.credential_env_var
        ):
            raise ValidationError(
                {
                    "credential_env_var": (
                        "Use an uppercase environment-variable name; never store "
                        "a credential value."
                    )
                }
            )

        invalid_countries = [
            country
            for country in self.country_codes
            if not isinstance(country, str)
            or len(country) != 2
            or not country.isalpha()
        ]
        if invalid_countries:
            raise ValidationError(
                {"country_codes": "Use two-letter ISO country codes."}
            )

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class OTPProviderRule(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.ForeignKey(
        OTPProvider,
        on_delete=models.CASCADE,
        related_name="country_rules",
    )
    country_code = models.CharField(max_length=2)
    is_active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    priority = models.PositiveSmallIntegerField(default=100)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("country_code", "-is_default", "priority")
        constraints = [
            models.UniqueConstraint(
                fields=("provider", "country_code"),
                name="acct_otp_rule_provider_country",
            ),
            models.UniqueConstraint(
                fields=("country_code",),
                condition=Q(is_default=True),
                name="acct_one_default_otp_country",
            ),
            models.CheckConstraint(
                condition=Q(is_default=False) | Q(is_active=True),
                name="acct_default_otp_rule_active",
            ),
        ]
        indexes = [
            models.Index(
                fields=("country_code", "is_active", "priority"),
                name="acct_otp_rule_country_idx",
            )
        ]

    def clean(self):
        super().clean()
        normalized_country = self.country_code.upper()
        if len(normalized_country) != 2 or not normalized_country.isalpha():
            raise ValidationError(
                {"country_code": "Use a two-letter ISO country code."}
            )
        if self.is_default and not self.is_active:
            raise ValidationError(
                {"is_active": "A default country rule must be active."}
            )

    def save(self, *args, **kwargs):
        self.country_code = self.country_code.upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.country_code} — {self.provider.code}"


class OTPRequest(models.Model):
    class Purpose(models.TextChoices):
        REGISTRATION = "registration", "Registration"
        LOGIN = "login", "Login"
        PASSWORD_RESET = "password_reset", "Password reset"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Sent"
        VERIFIED = "verified", "Verified"
        FAILED = "failed", "Failed"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    mobile_number = models.CharField(max_length=16)
    country_code = models.CharField(max_length=2)
    purpose = models.CharField(max_length=32, choices=Purpose.choices)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    provider = models.ForeignKey(
        OTPProvider,
        on_delete=models.PROTECT,
        related_name="otp_requests",
        null=True,
        blank=True,
    )
    code_hash = models.CharField(max_length=128, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    verification_attempts = models.PositiveSmallIntegerField(default=0)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("mobile_number", "purpose", "created_at"),
                name="acct_otp_mobile_time_idx",
            ),
            models.Index(
                fields=("requested_ip", "created_at"),
                name="accounts_otp_ip_created_idx",
            ),
            models.Index(
                fields=("status", "expires_at"),
                name="accounts_otp_status_expiry_idx",
            ),
        ]

    def __str__(self):
        return f"{self.mobile_number} — {self.purpose} — {self.status}"


class OTPProviderAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    otp_request = models.ForeignKey(
        OTPRequest,
        on_delete=models.CASCADE,
        related_name="provider_attempts",
    )
    provider = models.ForeignKey(
        OTPProvider,
        on_delete=models.PROTECT,
        related_name="otp_attempts",
    )
    succeeded = models.BooleanField(default=False)
    error_code = models.CharField(max_length=64, blank=True)
    provider_reference = models.CharField(max_length=255, blank=True)
    duration_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)
        indexes = [
            models.Index(
                fields=("otp_request", "created_at"),
                name="acct_otp_attempt_req_idx",
            ),
            models.Index(
                fields=("provider", "succeeded", "created_at"),
                name="acct_otp_attempt_prov_idx",
            ),
        ]

    def __str__(self):
        result = "success" if self.succeeded else "failure"
        return f"{self.provider.code} — {result}"
