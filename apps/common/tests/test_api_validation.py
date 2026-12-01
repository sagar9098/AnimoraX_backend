import pytest
from rest_framework.test import APIClient

from apps.common.api_serializers import CharField, FloatField, Serializer
from apps.marketplace.models import CommerceExpense

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def enable_cache(settings):
    settings.API_CACHE_ENABLED = True


@pytest.mark.parametrize(
    "query",
    [
        "page=0",
        "page=abc",
        "page_size=1000",
        "in_stock=maybe",
        "min_price=NaN",
        "min_price=-1",
        "min_price=20&max_price=10",
        "page=1&page=2",
        "ordering=internal_private_field",
    ],
)
def test_public_query_inputs_fail_before_database_filters(query):
    response = APIClient().get("/api/v1/products/?" + query)
    assert response.status_code == 400, (
        response.data if hasattr(response, "data") else response.content
    )


@pytest.mark.parametrize(
    "body",
    [
        b'{"email":"a","email":"b"}',
        b'{"score":NaN}',
        b'{"score":Infinity}',
        b'{"score":1e9999}',
    ],
)
def test_duplicate_or_nonfinite_json_is_rejected(body):
    response = APIClient().post(
        "/api/v1/auth/register/", body, content_type="application/json"
    )
    assert response.status_code == 400


def test_serializer_rejects_unknown_keys_and_nonfinite_float():
    class Input(Serializer):
        name = CharField(max_length=10)
        score = FloatField()

    for data in (
        {"name": "valid", "score": 1, "extra": True},
        {"name": "valid", "score": float("nan")},
        {"name": "x" * 11, "score": 1},
    ):
        assert not Input(data=data).is_valid()


def test_report_cache_never_bypasses_permissions_or_leaks_other_seller():
    from apps.orders.tests.factories import build_order_setup

    data = build_order_setup()
    a, b = data["sellers"]
    CommerceExpense.objects.create(
        owner=a,
        category="A",
        description="Packing",
        amount="10",
        currency="INR",
        incurred_on="2026-11-30",
        reference="A",
    )
    client = APIClient()
    client.force_authenticate(a)
    url = "/api/v1/seller/marketplace/reports/?kind=expenses"
    first = client.get(url)
    assert first.status_code == 200
    assert client.get(url)["X-API-Cache"] == "HIT"
    client.force_authenticate(b)
    assert client.get(url).data["data"]["rows"] == []
    client.force_authenticate(None)
    assert client.get(url).status_code in (401, 403)


def test_successful_write_invalidates_public_cache_after_commit(
    django_capture_on_commit_callbacks,
):
    from apps.catalogue.models import Category

    client = APIClient()
    url = "/api/v1/catalogue/categories/tree/"
    first = client.get(url)
    assert first.status_code == 200
    assert client.get(url)["X-API-Cache"] == "HIT"
    with django_capture_on_commit_callbacks(execute=True):
        Category.objects.create(name="New category", slug="new-cache-category")
    changed = client.get(url)
    assert changed["X-API-Cache"] == "MISS"
    assert "New category" in str(changed.data)
