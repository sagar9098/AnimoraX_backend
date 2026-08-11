import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalogue.models import (
    Attribute,
    Category,
    CategoryAttribute,
    Unit,
)

pytestmark = pytest.mark.django_db


def test_category_rejects_parent_cycle():
    root = Category.objects.create(name="Root", slug="root")
    child = Category.objects.create(name="Child", slug="child", parent=root)
    root.parent = child

    with pytest.raises(ValidationError) as error:
        root.full_clean()

    assert "parent" in error.value.message_dict


def test_unit_requires_zero_precision_when_decimals_are_disabled():
    unit = Unit(
        name="Piece",
        code="piece",
        symbol="pc",
        unit_type=Unit.UnitType.COUNT,
        allows_decimal=False,
        decimal_precision=2,
    )

    with pytest.raises(ValidationError):
        unit.full_clean()


def test_category_attribute_assignment_is_unique():
    category = Category.objects.create(name="Mobiles", slug="mobiles")
    attribute = Attribute.objects.create(
        name="RAM",
        code="ram",
        data_type=Attribute.DataType.DROPDOWN,
    )
    CategoryAttribute.objects.create(
        category=category,
        attribute=attribute,
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        CategoryAttribute.objects.create(
            category=category,
            attribute=attribute,
        )
