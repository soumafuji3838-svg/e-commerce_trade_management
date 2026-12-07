from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from dropship.domain.checks import CheckInput, ItemView, Snapshot, run_checks
from dropship.domain.sku_master import parse_sku_master

JST = ZoneInfo("Asia/Tokyo")
NOW = datetime(2027, 1, 6, 10, 30, tzinfo=JST)  # 水曜 締め前


@pytest.fixture
def base(settings, fixtures_dir):
    skus = parse_sku_master(fixtures_dir / "sku_master.csv", set(settings.suppliers)).skus
    return CheckInput(
        order_id="503-1", now_local=NOW, ship_by=datetime(2027, 1, 8, 23, 59, tzinfo=JST),
        order_total=5690, shipping_charged=0, region="honshu", pii_available=True,
        is_gift=False, has_delivery_preference=False,
        items=(ItemView("NICOTT-KB-3SET", 1, 5690),), skus=skus, suppliers=settings.suppliers,
        snapshots={"NICOTT-KB-3SET": Snapshot(NOW - timedelta(days=1), "on_sale", None)},
        recent_same_buyer=0, recent_same_address=0, settings=settings,
    )


def failed(ci):
    return {r.name: r.reason for r in run_checks(ci) if not r.passed}


def test_all_ok(base):
    assert failed(base) == {}


def test_unknown_sku_stops_other_checks(base):
    r = run_checks(replace(base, items=(ItemView("NOPE", 1, 5690),)))
    assert len(r) == 1 and not r[0].passed and "対応表にないSKU" in r[0].reason


def test_quantity_two_needs_review(base):
    assert "scope" in failed(replace(base, items=(ItemView("NICOTT-KB-3SET", 2, 11380),), order_total=11380))


def test_inactive_listing(base):
    f = failed(replace(base, items=(ItemView("INACTIVE-1", 1, 5690),),
                       snapshots={"INACTIVE-1": Snapshot(NOW, "on_sale", None)}))
    assert "listing_active" in f


@pytest.mark.parametrize("snap,word", [
    (None, "一度も記録されていません"),
    (Snapshot(NOW - timedelta(days=8), "on_sale", None), "古すぎます"),
    (Snapshot(NOW, "discontinued", None), "販売終了"),
    (Snapshot(NOW, "check", None), "要確認"),
])
def test_stock_problems(base, snap, word):
    assert word in failed(replace(base, snapshots={"NICOTT-KB-3SET": snap}))["stock"]


def test_low_profit(base):
    # 卸価格は1000円×3個。販売価格を下げると利益不足
    assert "利益率" in failed(replace(base, items=(ItemView("NICOTT-KB-3SET", 1, 5000),), order_total=5000))["profit"]


@pytest.mark.parametrize("region,label", [("hokkaido", "北海道"), ("okinawa", "沖縄"), ("remote_island", "離島")])
def test_excluded_regions_need_review(base, region, label):
    f = failed(replace(base, region=region))
    assert "配送対象外" in f["region"] and label in f["region"]


def test_regional_threshold_still_configurable(base, settings):
    # 対象外の設定を外した場合の挙動（地域別の利益率下限と受取送料）
    from decimal import Decimal
    s2 = replace(settings, excluded_regions=frozenset())
    assert "profit" in failed(replace(base, region="hokkaido", settings=s2))
    s3 = replace(s2, min_margin_rate_by_region={"hokkaido": Decimal("0.14")})
    assert "profit" not in failed(replace(base, region="hokkaido", settings=s3))
    assert "profit" in failed(replace(base, region="okinawa", settings=s2))  # 追加送料なし → 赤字
    ok = replace(base, region="okinawa", shipping_charged=6000, order_total=11690, settings=s2)
    assert "profit" not in failed(ok)


def test_deadline_missed_after_cutoff_friday(base):
    late = replace(base, now_local=datetime(2027, 1, 8, 13, 0, tzinfo=JST),
                   ship_by=datetime(2027, 1, 12, 23, 59, tzinfo=JST),
                   snapshots={"NICOTT-KB-3SET": Snapshot(datetime(2027, 1, 8, 9, 0, tzinfo=JST), "on_sale", None)})
    assert "間に合いません" in failed(late)["deadline"]


def test_no_ship_by(base):
    assert "deadline" in failed(replace(base, ship_by=None))


def test_high_value(base):
    assert "高額" in failed(replace(base, order_total=20001))["order_amount"]
    assert "order_amount" not in failed(replace(base, order_total=20000))


def test_repeat_orders(base):
    assert "repeat_orders" in failed(replace(base, recent_same_address=2))
    assert "repeat_orders" not in failed(replace(base, recent_same_buyer=1))


def test_region_unknown(base):
    assert "region" in failed(replace(base, region="unknown"))
    # 住所なしモードではNGにしない（発注時に人が確認）
    assert "region" not in failed(replace(base, region="unknown", pii_available=False))


def test_gift_and_preference(base):
    assert "special_request" in failed(replace(base, is_gift=True))
    assert "special_request" in failed(replace(base, has_delivery_preference=True))
