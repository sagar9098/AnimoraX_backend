from rest_framework.routers import DefaultRouter

from .views import (
    InventoryReservationViewSet,
    InventoryTransactionViewSet,
    InventoryViewSet,
    WarehouseViewSet,
)

app_name = "seller-inventory"

router = DefaultRouter()
router.register("warehouses", WarehouseViewSet, basename="warehouse")
router.register("inventory", InventoryViewSet, basename="inventory")
router.register(
    "inventory-reservations",
    InventoryReservationViewSet,
    basename="inventory-reservation",
)
router.register(
    "inventory-transactions",
    InventoryTransactionViewSet,
    basename="inventory-transaction",
)

urlpatterns = router.urls
