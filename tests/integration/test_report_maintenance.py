from datetime import date, datetime, timezone

from dropship.adapters.amazon.mock import order_from_dict
from dropship.domain.status import Status
from dropship.services.fetch_orders import fetch_orders
from dropship.services.maintenance import apply_pii_retention, backup_db, check_health, record_heartbeat
from dropship.services.report import build_daily_report, send_daily_report
from tests.integration.test_tracking import _ordered_ctx
from dropship.services.tracking import add_tracking, confirm_shipments
from tests.helpers import make_ctx, order_dict


def _at(ctx, iso):
    fixed = datetime.fromisoformat(iso).astimezone(timezone.utc)
    ctx.clock = lambda: fixed


def test_daily_report(settings, fixtures_dir):
    orders = [order_dict("503-1", purchased="2027-01-06T00:30:00+09:00"),   # JSTで1/6（UTCでは1/5）
              order_dict("503-2", purchased="2027-01-06T23:30:00+09:00", buyer="b2"),
              order_dict("503-3", purchased="2027-01-07T00:10:00+09:00", buyer="b3"),  # 翌日分
              order_dict("503-4", sku="UNKNOWN", purchased="2027-01-06T12:00:00+09:00", buyer="b4", price=3000)]
    ctx = make_ctx(settings, fixtures_dir, orders, now="2027-01-07T08:00:00+09:00")
    fetch_orders(ctx)
    rep = build_daily_report(ctx, date(2027, 1, 6))
    assert rep.orders == 3 and rep.sales == 5690 * 2 + 3000
    # 1件あたり 5690 - 3000 - 693 - 854 = 1143円
    assert rep.profit == 1143 * 2
    assert rep.profit_after_reserve == (1143 - 171) * 2   # 返品引当3%（171円）
    assert rep.unknown_profit_orders == ["503-4"]
    send_daily_report(ctx, date(2027, 1, 6))
    level, title, lines = ctx.notifier.sent[-1]
    assert "日次レポート 2027-01-06" in title and "ドライラン" in title
    assert any("売上 14,380円" in x for x in lines)
    assert all("テスト" not in x for x in lines)


def test_pii_retention_and_completion(settings, fixtures_dir, tmp_path):
    ctx = _ordered_ctx(settings, fixtures_dir, tmp_path, dry_run=False)
    add_tracking(ctx, "503-1", "佐川急便", "123456789012")  # 出荷日 1/6
    confirm_shipments(ctx)
    assert ctx.repo.get_order("503-1")["status"] == Status.SHIP_CONFIRMED
    r = apply_pii_retention(ctx)
    assert r.scheduled == ["503-1"] and r.purged == []
    # 出荷1/6 + 想定配達7日 + 30日 = 2/12 以降に削除
    _at(ctx, "2027-02-11T12:00:00+09:00")
    assert apply_pii_retention(ctx).purged == []
    _at(ctx, "2027-02-12T12:00:00+09:00")
    assert apply_pii_retention(ctx).purged == ["503-1"]
    assert ctx.repo.get_pii("503-1") is None
    assert ctx.repo.get_order("503-1")["pii_status"] == "purged"
    assert apply_pii_retention(ctx).completed == ["503-1"]
    assert ctx.repo.get_order("503-1")["status"] == Status.COMPLETED
    actions = [a["action"] for a in ctx.repo.audit_trail("order", "503-1")]
    assert "pii_purged" in actions


def test_cancelled_order_pii_is_purged(settings, fixtures_dir):
    ctx = make_ctx(settings, fixtures_dir, [order_dict("503-1")])
    fetch_orders(ctx)
    ctx.amazon.orders = [order_from_dict(order_dict("503-1", status="Canceled"))]
    ctx.repo.kv_set("orders.last_fetch", "2027-01-01T00:00:00+00:00")
    fetch_orders(ctx)
    assert apply_pii_retention(ctx).purged == ["503-1"]


def test_backup_and_health(settings, fixtures_dir, tmp_path):
    ctx = make_ctx(settings, fixtures_dir, [], tmp_path=tmp_path)
    p = backup_db(ctx)
    assert p.exists() and oct(p.stat().st_mode)[-3:] == "600"
    assert check_health(ctx, {"orders": 45}) == ["orders: 一度も正常終了していません"]
    record_heartbeat(ctx, "orders")
    assert check_health(ctx, {"orders": 45}) == []
    _at(ctx, "2027-01-06T12:00:00+09:00")
    assert "最後の正常終了" in check_health(ctx, {"orders": 45})[0]
