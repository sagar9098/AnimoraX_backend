from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q

from .models import Record


class NamedTax(Record):
    payer = models.CharField(
        max_length=12,
        choices=(("customer", "Customer"), ("seller", "Seller absorbs tax")),
        default="customer",
    )
    tax_category = models.ForeignKey(
        "catalogue.TaxCategory", on_delete=models.PROTECT, related_name="named_taxes"
    )
    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=50)
    rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    country_code = models.CharField(
        max_length=2, blank=True, validators=[RegexValidator(r"^[A-Z]{2}$")]
    )
    state = models.CharField(max_length=120, blank=True)
    is_included = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("code", "created_at")
        constraints = [
            models.UniqueConstraint(
                fields=("tax_category", "code", "country_code", "state"),
                name="named_tax_category_location_unique",
            ),
            models.CheckConstraint(
                condition=Q(rate__gte=0) & Q(rate__lte=100), name="named_tax_rate_valid"
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.rate}%)"
