from decimal import Decimal

from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import CUSTOMER_ROLE, SELLER_ROLE
from apps.carts.models import Cart, CartItem
from apps.catalogue.models import Category, TaxCategory, Unit
from apps.checkout.models import Address
from apps.inventory.models import Inventory, Warehouse
from apps.products.models import Product, ProductVariant
from apps.shipping.models import ShippingProvider, ShippingServiceArea


def build_order_setup():
    customer = User.objects.create_user(
        email="order-customer@example.com",
        password="Strong-test-password-123",
    )
    customer.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    sellers = []
    for index in (1, 2):
        seller = User.objects.create_user(
            email=f"order-seller-{index}@example.com",
            password="Strong-test-password-123",
        )
        seller.groups.add(Group.objects.get(name=SELLER_ROLE))
        sellers.append(seller)
    tax = TaxCategory.objects.create(
        name="Order GST",
        code="order-gst",
        rate="10.00",
    )
    category = Category.objects.create(
        name="Order products",
        slug="order-products",
        tax_category=tax,
    )
    unit = Unit.objects.create(
        name="Order piece",
        code="order-piece",
        symbol="pc",
        unit_type=Unit.UnitType.COUNT,
    )
    variants = []
    inventories = []
    for index, (seller, price) in enumerate(
        zip(sellers, ("100.00", "50.00"), strict=True),
        1,
    ):
        product = Product.objects.create(
            seller=seller,
            category=category,
            base_unit=unit,
            name=f"Order product {index}",
            slug=f"order-product-{index}",
            description="Order snapshot product",
            status=Product.Status.APPROVED,
        )
        variant = ProductVariant.objects.create(
            product=product,
            sku=f"ORDER-{index}",
            mrp=Decimal(price) + Decimal("20.00"),
            selling_price=price,
            weight="1.000",
            is_default=True,
        )
        warehouse = Warehouse.objects.create(
            seller=seller,
            name=f"Order warehouse {index}",
            code=f"order-warehouse-{index}",
            address_line_1=f"{index} Origin Road",
            city="Jaipur",
            state="Rajasthan",
            postal_code=f"30200{index}",
            country_code="IN",
            is_default=True,
        )
        inventory = Inventory.objects.create(
            warehouse=warehouse,
            variant=variant,
            on_hand_quantity="5.000",
        )
        variants.append(variant)
        inventories.append(inventory)
    provider = ShippingProvider.objects.create(
        name="Order manual shipping",
        code="order-manual",
        adapter_code="manual",
        configuration={
            "base_rate": "10.00",
            "per_kg_rate": "5.00",
            "estimated_days": 3,
        },
        is_global_default=True,
        supports_cod=True,
    )
    ShippingServiceArea.objects.create(
        provider=provider,
        country_code="IN",
        state="rajasthan",
        city="udaipur",
        postal_code="313001",
        supports_cod=True,
        maximum_weight="10.000",
    )
    cart = Cart.objects.create(user=customer)
    CartItem.objects.create(cart=cart, variant=variants[0], quantity="2.000")
    CartItem.objects.create(cart=cart, variant=variants[1], quantity="1.000")
    address = Address.objects.create(
        user=customer,
        label="Home",
        recipient_name="Order Customer",
        mobile_number="+919876543210",
        address_line_1="1 Destination Road",
        city="Udaipur",
        state="Rajasthan",
        postal_code="313001",
        country_code="IN",
        is_default=True,
    )
    client = APIClient()
    client.force_authenticate(customer)
    return {
        "client": client,
        "customer": customer,
        "sellers": sellers,
        "variants": variants,
        "inventories": inventories,
        "cart": cart,
        "address": address,
    }
