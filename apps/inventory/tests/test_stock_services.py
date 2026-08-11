from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

import pytest
from django.db import close_old_connections
from django.utils import timezone

from apps.accounts.models import User
from apps.catalogue.models import Category, Unit
from apps.inventory.models import (
    Inventory,
    InventoryReservation,
    InventoryTransaction,
    Warehouse,
)
from apps.inventory.services.stock import (
    InsufficientStock,
    InvalidInventoryOperation,
    InventoryOwnershipError,
    adjust_inventory,
    consume_reservation,
    expire_reservation,
    release_reservation,
    reserve_inventory,
)
from apps.products.models import Product, ProductVariant

pytestmark = pytest.mark.django_db


@pytest.fixture
def stock_setup():
    seller = User.objects.create_user(
        email="inventory-seller@example.com",
        password="Strong-test-password-123",
    )
    category = Category.objects.create(name="Inventory", slug="inventory")
    unit = Unit.objects.create(
        name="Inventory piece",
        code="inventory-piece",
        symbol="pc",
        unit_type=Unit.UnitType.COUNT,
    )
    product = Product.objects.create(
        seller=seller,
        category=category,
        base_unit=unit,
        name="Inventory product",
        slug="inventory-product",
        description="Inventory test product",
    )
    variant = ProductVariant.objects.create(
        product=product,
        sku="INV-001",
        mrp="100.00",
        selling_price="90.00",
    )
    warehouse = Warehouse.objects.create(
        seller=seller,
        name="Main warehouse",
        code="main",
        address_line_1="1 Market Road",
        city="Jaipur",
        state="Rajasthan",
        postal_code="302001",
        country_code="in",
        is_default=True,
    )
    return seller, warehouse, variant


def test_adjustment_creates_balance_and_immutable_snapshot(stock_setup):
    seller, warehouse, variant = stock_setup

    inventory, event = adjust_inventory(
        warehouse=warehouse,
        variant=variant,
        actor=seller,
        deltas={
            "on_hand_quantity": "12.500",
            "damaged_quantity": "1.000",
        },
        low_stock_threshold="5.000",
        reference="opening-stock",
        idempotency_key="adjust-opening",
    )

    assert inventory.on_hand_quantity == Decimal("12.500")
    assert inventory.available_quantity == Decimal("12.500")
    assert inventory.damaged_quantity == Decimal("1.000")
    assert event.on_hand_after == Decimal("12.500")
    assert event.damaged_after == Decimal("1.000")
    with pytest.raises(TypeError, match="immutable"):
        event.save()
    with pytest.raises(TypeError, match="immutable"):
        event.delete()


def test_adjustment_is_idempotent_and_negative_stock_rolls_back(stock_setup):
    seller, warehouse, variant = stock_setup
    first_inventory, first_event = adjust_inventory(
        warehouse=warehouse,
        variant=variant,
        actor=seller,
        deltas={"on_hand_quantity": "5.000"},
        idempotency_key="same-adjustment",
    )
    repeated_inventory, repeated_event = adjust_inventory(
        warehouse=warehouse,
        variant=variant,
        actor=seller,
        deltas={"on_hand_quantity": "5.000"},
        idempotency_key="same-adjustment",
    )

    assert repeated_inventory.id == first_inventory.id
    assert repeated_event.id == first_event.id
    assert InventoryTransaction.objects.count() == 1
    repeated_inventory.refresh_from_db()
    assert repeated_inventory.on_hand_quantity == Decimal("5.000")

    with pytest.raises(InvalidInventoryOperation):
        adjust_inventory(
            warehouse=warehouse,
            variant=variant,
            actor=seller,
            deltas={"on_hand_quantity": "-6.000"},
            idempotency_key="invalid-adjustment",
        )
    repeated_inventory.refresh_from_db()
    assert repeated_inventory.on_hand_quantity == Decimal("5.000")
    assert InventoryTransaction.objects.count() == 1


def test_reserve_release_and_consume_keep_balances_consistent(stock_setup):
    seller, warehouse, variant = stock_setup
    inventory, _ = adjust_inventory(
        warehouse=warehouse,
        variant=variant,
        actor=seller,
        deltas={"on_hand_quantity": "10.000"},
    )
    first = reserve_inventory(
        inventory=inventory,
        quantity="4.000",
        actor=seller,
        idempotency_key="cart-1",
    )
    repeated = reserve_inventory(
        inventory=inventory,
        quantity="4.000",
        actor=seller,
        idempotency_key="cart-1",
    )
    assert repeated.id == first.id

    inventory.refresh_from_db()
    assert inventory.reserved_quantity == Decimal("4.000")
    assert inventory.available_quantity == Decimal("6.000")

    release_reservation(reservation=first, actor=seller)
    release_reservation(reservation=first, actor=seller)
    inventory.refresh_from_db()
    assert inventory.on_hand_quantity == Decimal("10.000")
    assert inventory.reserved_quantity == Decimal("0.000")

    second = reserve_inventory(
        inventory=inventory,
        quantity="3.000",
        actor=seller,
        idempotency_key="cart-2",
    )
    consume_reservation(reservation=second, actor=seller)
    consume_reservation(reservation=second, actor=seller)
    inventory.refresh_from_db()
    assert inventory.on_hand_quantity == Decimal("7.000")
    assert inventory.reserved_quantity == Decimal("0.000")
    assert (
        InventoryReservation.objects.filter(
            status=InventoryReservation.Status.CONSUMED
        ).count()
        == 1
    )


def test_expired_reservation_releases_stock_without_a_user_actor(stock_setup):
    seller, warehouse, variant = stock_setup
    inventory, _ = adjust_inventory(
        warehouse=warehouse,
        variant=variant,
        actor=seller,
        deltas={"on_hand_quantity": "5.000"},
    )
    reservation = reserve_inventory(
        inventory=inventory,
        quantity="2.000",
        actor=seller,
        idempotency_key="expired-cart",
        expires_at=timezone.now(),
    )

    expired = expire_reservation(reservation=reservation)

    inventory.refresh_from_db()
    assert expired.status == InventoryReservation.Status.EXPIRED
    assert inventory.reserved_quantity == Decimal("0.000")
    event = InventoryTransaction.objects.get(
        reservation=reservation,
        transaction_type=InventoryTransaction.Type.RELEASE,
    )
    assert event.actor is None


def test_reservation_prevents_oversell_and_reports_low_stock(stock_setup):
    seller, warehouse, variant = stock_setup
    inventory, _ = adjust_inventory(
        warehouse=warehouse,
        variant=variant,
        actor=seller,
        deltas={"on_hand_quantity": "10.000"},
        low_stock_threshold="3.000",
    )
    reserve_inventory(
        inventory=inventory,
        quantity="7.000",
        actor=seller,
        idempotency_key="large-cart",
    )

    inventory.refresh_from_db()
    assert inventory.available_quantity == Decimal("3.000")
    assert inventory.is_low_stock
    with pytest.raises(InsufficientStock):
        reserve_inventory(
            inventory=inventory,
            quantity="4.000",
            actor=seller,
            idempotency_key="oversell-cart",
        )
    inventory.refresh_from_db()
    assert inventory.reserved_quantity == Decimal("7.000")


def test_seller_cannot_adjust_another_sellers_variant(stock_setup):
    _, warehouse, variant = stock_setup
    other_seller = User.objects.create_user(
        email="other-seller@example.com",
        password="Strong-test-password-123",
    )

    with pytest.raises(InventoryOwnershipError):
        adjust_inventory(
            warehouse=warehouse,
            variant=variant,
            actor=other_seller,
            deltas={"on_hand_quantity": "1.000"},
        )


@pytest.mark.django_db(transaction=True)
def test_concurrent_reservations_do_not_oversell(stock_setup):
    seller, warehouse, variant = stock_setup
    inventory, _ = adjust_inventory(
        warehouse=warehouse,
        variant=variant,
        actor=seller,
        deltas={"on_hand_quantity": "10.000"},
    )
    barrier = Barrier(2)

    def attempt(key):
        close_old_connections()
        local_inventory = Inventory.objects.select_related(
            "warehouse",
            "variant__product",
        ).get(pk=inventory.pk)
        local_seller = User.objects.get(pk=seller.pk)
        barrier.wait()
        try:
            reservation = reserve_inventory(
                inventory=local_inventory,
                quantity="7.000",
                actor=local_seller,
                idempotency_key=key,
            )
            return reservation.status
        except InsufficientStock:
            return "insufficient"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ("thread-one", "thread-two")))

    inventory.refresh_from_db()
    assert sorted(results) == ["active", "insufficient"]
    assert inventory.reserved_quantity == Decimal("7.000")
    assert inventory.available_quantity == Decimal("3.000")
    assert (
        InventoryReservation.objects.filter(
            status=InventoryReservation.Status.ACTIVE
        ).count()
        == 1
    )
