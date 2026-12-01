from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q

from .models import Record


class CurrencyRate(Record):
    checkout_enabled = models.BooleanField(default=False)
    base_currency = models.CharField(
        max_length=3, validators=[RegexValidator(r"^[A-Z]{3}$")]
    )
    code = models.CharField(max_length=3, validators=[RegexValidator(r"^[A-Z]{3}$")])
    name = models.CharField(max_length=80)
    symbol = models.CharField(max_length=8)
    rate = models.DecimalField(
        max_digits=22,
        decimal_places=10,
        validators=[MinValueValidator(Decimal("0.0000000001"))],
    )
    decimal_places = models.PositiveSmallIntegerField(
        default=2, validators=[MaxValueValidator(4)]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("code",)
        constraints = [
            models.UniqueConstraint(
                fields=("base_currency", "code"), name="currency_base_code_unique"
            ),
            models.CheckConstraint(
                condition=Q(rate__gt=0), name="currency_rate_positive"
            ),
        ]

    def __str__(self):
        return f"{self.base_currency}/{self.code}"


class FundingBonusCampaign(Record):
    name = models.CharField(max_length=180)
    currency = models.CharField(
        max_length=3, validators=[RegexValidator(r"^[A-Z]{3}$")]
    )
    bonus_type = models.CharField(
        max_length=12, choices=(("fixed", "Fixed"), ("percentage", "Percentage"))
    )
    value = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(0)]
    )
    minimum_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    maximum_bonus = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    priority = models.PositiveSmallIntegerField(default=100)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("priority", "created_at")
        constraints = [
            models.CheckConstraint(
                condition=Q(ends_at__gt=F("starts_at")),
                name="funding_bonus_window_valid",
            ),
            models.CheckConstraint(
                condition=Q(value__gte=0) & Q(minimum_amount__gte=0),
                name="funding_bonus_amounts_valid",
            ),
            models.CheckConstraint(
                condition=~Q(bonus_type="percentage") | Q(value__lte=100),
                name="funding_bonus_percent_valid",
            ),
        ]

    def __str__(self):
        return self.name
