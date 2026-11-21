from rest_framework.routers import DefaultRouter

from .admin_views import (
    AdminAttributeValueViewSet,
    AdminAttributeViewSet,
    AdminBrandViewSet,
    AdminCategoryAttributeViewSet,
    AdminCategoryViewSet,
    AdminReturnPolicyViewSet,
    AdminTaxCategoryViewSet,
    AdminTaxRuleViewSet,
    AdminUnitViewSet,
    CatalogueAuditEventViewSet,
)

app_name = "catalogue-admin"

router = DefaultRouter()
router.register("categories", AdminCategoryViewSet, basename="category")
router.register("brands", AdminBrandViewSet, basename="brand")
router.register("units", AdminUnitViewSet, basename="unit")
router.register("attributes", AdminAttributeViewSet, basename="attribute")
router.register(
    "attribute-values",
    AdminAttributeValueViewSet,
    basename="attribute-value",
)
router.register(
    "category-attributes",
    AdminCategoryAttributeViewSet,
    basename="category-attribute",
)
router.register(
    "tax-categories",
    AdminTaxCategoryViewSet,
    basename="tax-category",
)
router.register("tax-rules", AdminTaxRuleViewSet, basename="tax-rule")
router.register(
    "return-policies",
    AdminReturnPolicyViewSet,
    basename="return-policy",
)
router.register(
    "audit-events",
    CatalogueAuditEventViewSet,
    basename="audit-event",
)

urlpatterns = router.urls
