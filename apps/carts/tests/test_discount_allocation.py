from decimal import Decimal

import pytest

from apps.carts.services.pricing import allocate_discount


@pytest.mark.parametrize(
    "bases,amount",
    [
        (["100"] * 4, "0.02"),
        (["1"] * 99 + ["0.01"], "0.49"),
        (["0", "0.01", "999.99"], "1000"),
        (["0.01"] * 100, "0.99"),
        (["10", "20", "30"], "0"),
        ([], "0"),
    ],
)
def test_coupon_shares_balance_without_negative_lines(bases, amount):
    bases = list(map(Decimal, bases))
    amount = Decimal(amount)
    shares = allocate_discount(amount, bases)
    assert sum(shares, Decimal(0)) == amount
    assert all(0 <= share <= base for share, base in zip(shares, bases, strict=True))
    assert shares == allocate_discount(amount, bases)
