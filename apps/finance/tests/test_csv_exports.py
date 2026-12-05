import csv
import io

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.finance.models import SellerLedgerEntry
from apps.marketplace.models import BusinessSettings


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["seller", "admin"])
def test_finance_csv_neutralizes_formulas_without_changing_amounts(role):
    seller = User.objects.create_user(email="csv-seller@example.test")
    seller.groups.add(Group.objects.get(name="seller"))
    actor = seller
    if role == "admin":
        actor = User.objects.create_user(email="csv-admin@example.test")
        actor.groups.add(Group.objects.get(name="admin"))
    payloads = ["=1+1", "\t+1+1", "  @SUM(1,2)", "Normal service credit"]
    for index, description in enumerate(payloads):
        SellerLedgerEntry.objects.create(
            seller=seller,
            entry_type="penalty",
            idempotency_key=f"csv-penalty-{index}",
            net_amount="-5.00",
            description=description,
            occurred_at=timezone.now(),
        )
    client = APIClient()
    client.force_authenticate(actor)
    url = (
        "/api/v1/seller/finance/report/"
        if role == "seller"
        else f"/api/v1/admin/finance/reports/{seller.pk}/"
    )
    response = client.get(url, {"output": "csv"})
    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.content.decode())))
    header = next(i for i, row in enumerate(rows) if row and row[0] == "id")
    exported = [dict(zip(rows[header], row, strict=True)) for row in rows[header + 1 :]]
    descriptions = {row["description"] for row in exported}
    assert descriptions == {
        "'" + value if index < 3 else value for index, value in enumerate(payloads)
    }
    assert all(row["net_amount"] == "-5.00" for row in exported)


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["seller", "admin"])
@pytest.mark.parametrize("disabled", ["reports_enabled", "report_exports_enabled"])
def test_finance_exports_respect_platform_report_controls(role, disabled):
    actor = User.objects.create_user(email=f"csv-policy-{role}@example.test")
    actor.groups.add(Group.objects.get(name=role))
    config, _ = BusinessSettings.objects.get_or_create(pk=1)
    setattr(config, disabled, False)
    config.save(update_fields=(disabled,))
    client = APIClient()
    client.force_authenticate(actor)
    url = (
        "/api/v1/seller/finance/report/"
        if role == "seller"
        else f"/api/v1/admin/finance/reports/{actor.pk}/"
    )
    assert client.get(url, {"output": "csv"}).status_code == 400
    expected = 400 if disabled == "reports_enabled" else 200
    assert client.get(url, {"output": "json"}).status_code == expected
