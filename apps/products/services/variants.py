from itertools import product as cartesian_product

from django.conf import settings
from django.db import IntegrityError, transaction

from apps.catalogue.models import CategoryAttribute

from ..models import ProductVariant, ProductVariantAttribute


class InvalidVariantCombination(Exception):
    def __init__(self, details=None):
        self.details = details or {}
        super().__init__("Invalid variant combination.")


class DuplicateVariantCombination(Exception):
    pass


def _validated_combination(product, attribute_values):
    attribute_values = list(attribute_values)
    attribute_ids = [value.attribute_id for value in attribute_values]
    if len(attribute_ids) != len(set(attribute_ids)):
        raise InvalidVariantCombination(
            {"attribute_values": "Use at most one value for each attribute."}
        )

    allowed_attribute_ids = set(
        CategoryAttribute.objects.filter(
            category=product.category,
            is_variant=True,
            attribute__is_active=True,
        ).values_list("attribute_id", flat=True)
    )
    invalid_attribute_ids = set(attribute_ids) - allowed_attribute_ids
    if invalid_attribute_ids:
        raise InvalidVariantCombination(
            {
                "attribute_values": (
                    "Every variant value must use a variant attribute "
                    "assigned to the product category."
                )
            }
        )

    return sorted(
        attribute_values,
        key=lambda value: (str(value.attribute_id), str(value.id)),
    )


def _combination_key(attribute_values):
    return "|".join(f"{value.attribute_id}:{value.id}" for value in attribute_values)


def create_variant(*, product, attribute_values, variant_data):
    values = _validated_combination(product, attribute_values)
    try:
        with transaction.atomic():
            variant = ProductVariant.objects.create(
                product=product,
                combination_key=_combination_key(values),
                **variant_data,
            )
            ProductVariantAttribute.objects.bulk_create(
                [
                    ProductVariantAttribute(
                        variant=variant,
                        attribute=value.attribute,
                        attribute_value=value,
                    )
                    for value in values
                ]
            )
            return variant
    except IntegrityError as error:
        raise DuplicateVariantCombination from error


def update_variant(*, variant, attribute_values, variant_data):
    values = (
        _validated_combination(variant.product, attribute_values)
        if attribute_values is not None
        else None
    )
    try:
        with transaction.atomic():
            variant = ProductVariant.objects.select_for_update().get(id=variant.id)
            for field_name, value in variant_data.items():
                setattr(variant, field_name, value)
            if values is not None:
                variant.combination_key = _combination_key(values)
            variant.full_clean()
            variant.save()

            if values is not None:
                variant.attribute_assignments.all().delete()
                ProductVariantAttribute.objects.bulk_create(
                    [
                        ProductVariantAttribute(
                            variant=variant,
                            attribute=value.attribute,
                            attribute_value=value,
                        )
                        for value in values
                    ]
                )
            return variant
    except IntegrityError as error:
        raise DuplicateVariantCombination from error


def generate_variant_combinations(
    *,
    product,
    attribute_value_groups,
    sku_prefix,
    variant_defaults,
):
    groups = [list(group) for group in attribute_value_groups]
    if not groups or any(not group for group in groups):
        raise InvalidVariantCombination(
            {"attribute_value_groups": "Provide at least one non-empty group."}
        )

    group_attribute_ids = []
    for group in groups:
        attribute_ids = {value.attribute_id for value in group}
        if len(attribute_ids) != 1:
            raise InvalidVariantCombination(
                {
                    "attribute_value_groups": (
                        "Each group must contain values from one attribute."
                    )
                }
            )
        if len({value.id for value in group}) != len(group):
            raise InvalidVariantCombination(
                {"attribute_value_groups": "Do not repeat an option value."}
            )
        group_attribute_ids.append(next(iter(attribute_ids)))

    if len(group_attribute_ids) != len(set(group_attribute_ids)):
        raise InvalidVariantCombination(
            {
                "attribute_value_groups": (
                    "Each variant attribute may appear in only one group."
                )
            }
        )

    combinations = list(cartesian_product(*groups))
    if len(combinations) > settings.PRODUCT_MAX_GENERATED_VARIANTS:
        raise InvalidVariantCombination(
            {
                "attribute_value_groups": (
                    "The requested combinations exceed the configured limit."
                )
            }
        )

    created_variants = []
    has_default = product.variants.filter(is_default=True).exists()
    try:
        with transaction.atomic():
            for index, combination in enumerate(combinations, start=1):
                title = " / ".join(value.label or value.value for value in combination)
                created_variants.append(
                    create_variant(
                        product=product,
                        attribute_values=combination,
                        variant_data={
                            **variant_defaults,
                            "title": title,
                            "sku": f"{sku_prefix}-{index:03d}",
                            "is_default": not has_default and index == 1,
                        },
                    )
                )
    except IntegrityError as error:
        raise DuplicateVariantCombination from error
    return created_variants
