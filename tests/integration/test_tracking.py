from dataclasses import replace
from datetime import datetime

import pytest

from dropship.adapters.suppliers.manual import ManualAdapter
from dropship.config import CarrierConfig
from dropship.domain.status import Status
from dropship.services import place_orders as ps
from dropship.services.alerts import deadline_alerts
from dropship.services.fetch_orders import fetch_orders
from dropship.services.precheck import precheck_orders
from dropship.services.tracking import add_tracking, confirm_shipments, import_tracking_inbox
from tests.helpers import make_ctx, order_dict


def _ordered_ctx(settings, fixtures_dir, tmp_path, *, dry_run=True, ids=("503-1",)):
    s = replace(settings, paths={**settings.paths, "outbox": tmp_path / "out", "inbox": tmp_path / "in"},
                carriers={**settings.carriers,
                          "sagawa": CarrierConfig("sagawa", "佐川急便", "TEST_SAGAWA", r"^[0-9]{12}$")})
    ctx = make_ctx(s, fixtures_dir, [order_dict(i, buyer=i) for i in ids], dry_run=dry_run)
    ctx.repo.add_snapshot(sku="NICOTT-KB-3SET", observed_at=datetime.fromisoformat("2027-01-06T09:00:00+09:00"),
                          source="csv", sale_status="on_sale", quantity=None, wholesale_price_incl_tax=1000)
    fetch_orders(ctx)
    precheck_orders(ctx)
    ps.place_orders(ctx, {"manual": ManualAdapter()})
    for i in ids:
        ps.mark_placed(ctx, i, supplier_ref="NS-" + i, by="運用者A")
    return ctx


def test_tracking_and_confirm(settings, fixtures_dir, tmp_path):
    ctx = _ordered_ctx(settings, fixtures_dir, tmp_path, dry_run=False)
    assert add_tracking(ctx, "503-1", "佐川急便", "1234-5678-9012") == "imported"
    assert ctx.repo.get_order("503-1")["status"] == Status.SHIPPED
    assert add_tracking(ctx, "503-1", "sagawa", "123456789012") == "duplicate"
    r = confirm_shipments(ctx)
    assert r.confirmed == ["503-1"]
    c = ctx.amazon.confirmations[0]
    assert c.carrier_code == "TEST_SAGAWA" and c.tracking_number == "123456789012"
    assert c.order_item_ids == ("03-11",)  # 注文明細IDが渡る
    assert ctx.repo.get_order("503-1")["status"] == Status.SHIP_CONFIRMED
    # 二重通知しない
    assert confirm_shipments(ctx).confirmed == []
    assert len(ctx.amazon.confirmations) == 1


def test_dry_run_does_not_send(settings, fixtures_dir, tmp_path):
    ctx = _ordered_ctx(settings, fixtures_dir, tmp_path, dry_run=True)
    add_tracking(ctx, "503-1", "佐川急便", "123456789012")
    r = confirm_shipments(ctx)
    assert r.dry_run == ["503-1"] and ctx.amazon.confirmations == []
    assert ctx.repo.get_order("503-1")["status"] == Status.SHIPPED


@pytest.mark.parametrize("carrier,tracking,word", [
    ("クロネコ", "123456789012", "carriers.yaml にありません"),
    ("佐川急便", "12345", "形式"),
])
def test_invalid_tracking(settings, fixtures_dir, tmp_path, carrier, tracking, word):
    ctx = _ordered_ctx(settings, fixtures_dir, tmp_path)
    with pytest.raises(ValueError, match=word):
        add_tracking(ctx, "503-1", carrier, tracking)


def test_tracking_before_mark_placed_is_rejected(settings, fixtures_dir, tmp_path):
    s = replace(settings, paths={**settings.paths, "outbox": tmp_path / "out"})
    ctx = make_ctx(s, fixtures_dir, [order_dict("503-1")])
    ctx.repo.add_snapshot(sku="NICOTT-KB-3SET", observed_at=datetime.fromisoformat("2027-01-06T09:00:00+09:00"),
                          source="csv", sale_status="on_sale", quantity=None, wholesale_price_incl_tax=1000)
    fetch_orders(ctx); precheck_orders(ctx); ps.place_orders(ctx, {"manual": ManualAdapter()})
    with pytest.raises(ValueError, match="mark-placed"):
        add_tracking(ctx, "503-1", "佐川急便", "123456789012")


def test_retry_then_review(settings, fixtures_dir, tmp_path):
    ctx = _ordered_ctx(settings, fixtures_dir, tmp_path, dry_run=False)
    add_tracking(ctx, "503-1", "佐川急便", "123456789012")
    ctx.amazon.fail_times = 10
    for _ in range(3):
        confirm_shipments(ctx)
    assert ctx.repo.get_order("503-1")["status"] == Status.NEEDS_REVIEW
    assert confirm_shipments(ctx).failed == {}  # 上限後は送らない


def test_unverified_carrier_code_blocks_live_send(settings, fixtures_dir, tmp_path):
    ctx = _ordered_ctx(settings, fixtures_dir, tmp_path, dry_run=False)
    ctx.settings = replace(ctx.settings, carriers=settings.carriers)  # amazon_code = TODO_VERIFY
    add_tracking(ctx, "503-1", "佐川急便", "123456789012")
    r = confirm_shipments(ctx)
    assert "CarrierCode が未設定" in r.failed["503-1"]
    assert ctx.amazon.confirmations == []
    assert ctx.repo.get_order("503-1")["status"] == Status.NEEDS_REVIEW


def test_sending_state_is_not_resent(settings, fixtures_dir, tmp_path):
    ctx = _ordered_ctx(settings, fixtures_dir, tmp_path, dry_run=False)
    add_tracking(ctx, "503-1", "佐川急便", "123456789012")
    sh = ctx.repo.get_shipments("503-1")[0]
    ctx.repo.update_shipment(sh["id"], state="sending")  # 送信中に落ちた想定
    r = confirm_shipments(ctx)
    assert "不明" in r.failed["503-1"] and ctx.amazon.confirmations == []


def test_csv_import(settings, fixtures_dir, tmp_path):
    ctx = _ordered_ctx(settings, fixtures_dir, tmp_path, ids=("503-1", "503-2"))
    inbox = tmp_path / "in"
    inbox.mkdir()
    (inbox / "tracking_20270107.csv").write_text(
        "注文ID,配送業者,追跡番号,出荷日\n503-1,佐川急便,123456789012,2027/01/07\n503-2,佐川急便,999,2027/01/07\n"
        "503-404,佐川急便,123456789013,\n", encoding="utf-8")
    r = import_tracking_inbox(ctx)
    assert r.imported == ["503-1"]
    assert len(r.errors) == 2
    assert not (inbox / "tracking_20270107.csv").exists()
    assert list((inbox / "processed").iterdir())


def test_deadline_alerts(settings, fixtures_dir, tmp_path):
    ctx = _ordered_ctx(settings, fixtures_dir, tmp_path, ids=("503-1",))
    # 出荷期限 1/8 23:59。現在 1/6 → 通知なし、1/7 → 明日まで、1/9 → 期限切れ
    assert deadline_alerts(ctx).tomorrow == []
    fixed = datetime.fromisoformat("2027-01-07T09:00:00+09:00")
    ctx.clock = lambda: fixed
    assert deadline_alerts(ctx).tomorrow == ["503-1"]
    fixed2 = datetime.fromisoformat("2027-01-09T09:00:00+09:00")
    ctx.clock = lambda: fixed2
    assert deadline_alerts(ctx).overdue == ["503-1"]
    add_tracking(ctx, "503-1", "佐川急便", "123456789012")
    assert deadline_alerts(ctx).overdue == []
