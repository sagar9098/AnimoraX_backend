from django.urls import path

from .views import (
    AttributeListView,
    BrandListView,
    CategorySchemaView,
    CategoryTreeView,
    ReturnPolicyListView,
    TaxCategoryListView,
    UnitListView,
)

app_name = "catalogue"

urlpatterns = [
    path("categories/tree/", CategoryTreeView.as_view(), name="category-tree"),
    path(
        "categories/<slug:slug>/schema/",
        CategorySchemaView.as_view(),
        name="category-schema",
    ),
    path("brands/", BrandListView.as_view(), name="brand-list"),
    path("units/", UnitListView.as_view(), name="unit-list"),
    path("attributes/", AttributeListView.as_view(), name="attribute-list"),
    path(
        "tax-categories/",
        TaxCategoryListView.as_view(),
        name="tax-category-list",
    ),
    path(
        "return-policies/",
        ReturnPolicyListView.as_view(),
        name="return-policy-list",
    ),
]
