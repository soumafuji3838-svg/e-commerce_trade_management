from decimal import Decimal

import pytest

from dropship.domain.profit import order_profit, required_sale_price


def test_required_price_matches_operations_doc():
    # (1000円 × 3個 + 693円) ÷ 0.65 = 5681.5... → 10円切り上げで 5690円
    assert required_sale_price(
        wholesale_price_incl_tax=1000, units=3, shipping_fee=693,
        referral_fee_rate=Decimal("0.15"), target_margin_rate=Decimal("0.20"),
    ) == 5690


def test_required_price_rounds_up_even_when_exact():
    # (650 + 0) ÷ 0.65 = 1000 ちょうど → 1000
    assert required_sale_price(
        wholesale_price_incl_tax=650, units=1, shipping_fee=0,
        referral_fee_rate=Decimal("0.15"), target_margin_rate=Decimal("0.20"),
    ) == 1000


def test_required_price_invalid_rates():
    with pytest.raises(ValueError):
        required_sale_price(wholesale_price_incl_tax=1, units=1, shipping_fee=0,
                            referral_fee_rate=Decimal("0.5"), target_margin_rate=Decimal("0.5"))


def test_price_from_formula_gives_at_least_20_percent_for_honshu():
    price = 5690
    r = order_profit(item_price=price, shipping_charged=0, cost=3000, shipping_fee=693,
                     referral_fee_rate=Decimal("0.15"))
    assert r.referral_fee == 854  # 5690 × 0.15 = 853.5 → 854
    assert r.profit == 5690 - 3000 - 693 - 854
    assert r.margin_rate >= Decimal("0.20")


def test_hokkaido_extra_fee_drops_below_20_percent():
    r = order_profit(item_price=5690, shipping_charged=0, cost=3000, shipping_fee=990,
                     referral_fee_rate=Decimal("0.15"))
    assert r.margin_rate < Decimal("0.20")


def test_return_reserve_is_deducted():
    r = order_profit(item_price=10000, shipping_charged=0, cost=5000, shipping_fee=693,
                     referral_fee_rate=Decimal("0.15"), return_reserve_rate=Decimal("0.03"))
    assert r.return_reserve == 300
    assert r.profit == 10000 - 5000 - 693 - 1500 - 300


def test_referral_fee_includes_shipping_charged():
    r = order_profit(item_price=5690, shipping_charged=4500, cost=3000, shipping_fee=5130,
                     referral_fee_rate=Decimal("0.15"))
    assert r.referral_fee == 1529  # (5690 + 4500) × 0.15 = 1528.5 → 四捨五入で 1529
