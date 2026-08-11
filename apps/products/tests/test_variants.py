import pytest
from django.core.exceptions import ValidationError

from apps.accounts.models import User
from apps.catalogue.models import (
    Attribute,
    AttributeValue,
    Category,
    CategoryAttribute,
    Unit,
)
from apps.products.models import Product, ProductImage
from apps.products.services.variants import (
    DuplicateVariantCombination,
    create_variant,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def product_setup():
    seller = User.objects.create_user(
        email="seller@example.com",
        password="Strong-test-password-123",
    )
    category = Category.objects.create(name="Fashion", slug="fashion")
    unit = Unit.objects.create(
        name="Piece",
        code="piece",
        symbol="pc",
        unit_type=Unit.UnitType.COUNT,
    )
    colour = Attribute.objects.create(
        name="Colour",
        code="colour",
        data_type=Attribute.DataType.COLOUR,
    )
    size = Attribute.objects.create(
        name="Size",
        code="size",
        data_type=Attribute.DataType.SIZE,
    )
    CategoryAttribute.objects.create(
        category=category,
        attribute=colour,
        is_variant=True,
    )
    CategoryAttribute.objects.create(
        category=category,
        attribute=size,
        is_variant=True,
    )
    red = AttributeValue.objects.create(
        attribute=colour,
        value="red",
    )
    medium = AttributeValue.objects.create(
        attribute=size,
        value="m",
    )
    product = Product.objects.create(
        seller=seller,
        category=category,
        base_unit=unit,
        name="T-shirt",
        slug="t-shirt",
        description="Cotton T-shirt",
    )
    return product, red, medium


def variant_data(sku):
    return {
        "sku": sku,
        "mrp": "1000.00",
        "selling_price": "800.00",
    }


def test_variant_combination_is_unique_regardless_of_input_order(product_setup):
    product, red, medium = product_setup
    create_variant(
        product=product,
        attribute_values=[red, medium],
        variant_data=variant_data("TS-RED-M"),
    )

    with pytest.raises(DuplicateVariantCombination):
        create_variant(
            product=product,
            attribute_values=[medium, red],
            variant_data=variant_data("TS-SECOND"),
        )


def test_product_image_variant_must_belong_to_same_product(product_setup):
    product, red, _ = product_setup
    other_product = Product.objects.create(
        seller=product.seller,
        category=product.category,
        base_unit=product.base_unit,
        name="Other",
        slug="other",
        description="Other product",
    )
    variant = create_variant(
        product=other_product,
        attribute_values=[red],
        variant_data=variant_data("OTHER-RED"),
    )
    image = ProductImage(
        product=product,
        variant=variant,
        image_url="https://cdn.example.com/image.jpg",
    )

    with pytest.raises(ValidationError):
        image.full_clean()
