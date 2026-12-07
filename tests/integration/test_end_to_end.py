"""受注から完了までの一連の流れ（Amazonと仕入先はモック）と、異常系。"""
from dataclasses import replace
from datetime import datetime, timezone

from dropship.adapters.amazon.mock import order_from_dict
from dropship.adapters.suppliers.manual import ManualAdapter
from dropship.config import CarrierConfig
from dropship.domain.status import Status
from dropship.infra.retry import RetryableError
from dropship.services import place_orders as ps
from dropship.services.fetch_orders import fetch_orders
from dropship.services.inventory_sync import sync_listings
from dropship.services.maintenance import apply_pii_retention
from dropship.services.precheck import precheck_orders
from dropship.services.report import build_daily_report
from dropship.services.tracking import add_tracking, confirm_shipments
from tests.helpers import make_ctx, order_dict


def _at(ctx, iso):
    fixed = datetime.fromisoformat(iso).astimezone(timezone.utc)
    ctx.clock = lambda: fixed


def test_full_lifecycle(settings, fixtures_dir, tmp_path):
    s = replace(settings, paths={**settings.paths, "outbox": tmp_path / "out"},
                carriers={**settings.carriers, "sagawa": CarrierConfig("sagawa", "佐川急便", "X", r"^[0-9]{12}$")})
    ctx = make_ctx(s, fixtures_dir, [order_dict("503-1")], dry_run=False)
    ctx.repo.add_snapshot(sku="NICOTT-KB-3SET", observed_at=datetime.fromisoformat("2027-01-06T09:00:00+09:00"),
                          source="csv", sale_status="on_sale", quantity=None, wholesale_price_incl_tax=1000)
    sync_listings(ctx)
    assert ctx.amazon.quantities["NICOTT-KB-3SET"] == 3

    fetch_orders(ctx)
    precheck_orders(ctx)
    ps.place_orders(ctx, {"manual": ManualAdapter()})
    ps.mark_placed(ctx, "503-1", supplier_ref="NS-1", by="運用者A")
    _at(ctx, "2027-01-07T15:00:00+09:00")
    add_tracking(ctx, "503-1", "佐川急便", "123456789012")
    confirm_shipments(ctx)
    assert ctx.repo.get_order("503-1")["status"] == Status.SHIP_CONFIRMED

    rep = build_daily_report(ctx, datetime(2027, 1, 6).date())
    assert rep.orders == 1 and rep.profit > 0 and rep.overdue == []

    _at(ctx, "2027-02-20T03:00:00+09:00")
    apply_pii_retention(ctx)
    apply_pii_retention(ctx)
    row = ctx.repo.get_order("503-1")
    assert row["status"] == Status.COMPLETED and row["pii_status"] == "purged"

    actions = [a["action"] for a in ctx.repo.audit_trail("order", "503-1")]
    assert actions[0] == "fetched" and "po_prepared" in actions and "tracking_imported" in actions
    assert "pii_purged" in actions
    # 監査ログ全体に個人情報が残っていない
    for (detail,) in ctx.repo.conn.execute("SELECT detail_json FROM audit_logs"):
        assert "テスト" not in detail and "03-0000-0000" not in detail


class _BrokenAmazon:
    def search_orders(self, since):
        raise RetryableError("HTTP 503")


def test_api_outage_does_not_advance_cursor(settings, fixtures_dir):
    ctx = make_ctx(settings, fixtures_dir, [order_dict("503-1")])
    ctx.amazon = _BrokenAmazon()
    r = fetch_orders(ctx)
    assert r.errors and ctx.repo.kv_get("orders.last_fetch") is None
    assert ctx.notifier.sent[-1][0] == "error"


def test_one_bad_order_does_not_stop_others(settings, fixtures_dir):
    good = order_dict("503-1")
    bad = order_dict("503-2", buyer="b2")
    ctx = make_ctx(settings, fixtures_dir, [bad, good])
    # 2件目の保存時に失敗させる
    orig = ctx.repo.upsert_order

    def flaky(o, **kw):
        if o.amazon_order_id == "503-2":
            raise RuntimeError("disk error")
        return orig(o, **kw)

    ctx.repo.upsert_order = flaky
    r = fetch_orders(ctx)
    assert r.new == ["503-1"] and len(r.errors) == 1
    assert ctx.repo.kv_get("orders.last_fetch") is None  # 失敗分を次回取り直す


def test_duplicate_fetch_never_double_orders(settings, fixtures_dir, tmp_path):
    s = replace(settings, paths={**settings.paths, "outbox": tmp_path / "out"})
    ctx = make_ctx(s, fixtures_dir, [order_dict("503-1")])
    ctx.repo.add_snapshot(sku="NICOTT-KB-3SET", observed_at=datetime.fromisoformat("2027-01-06T09:00:00+09:00"),
                          source="csv", sale_status="on_sale", quantity=None, wholesale_price_incl_tax=1000)
    for _ in range(3):
        ctx.amazon.orders = [order_from_dict(order_dict("503-1"))]
        ctx.repo.kv_set("orders.last_fetch", "2027-01-01T00:00:00+00:00")
        fetch_orders(ctx)
        precheck_orders(ctx)
        ps.place_orders(ctx, {"manual": ManualAdapter()})
    assert len(ctx.repo.get_purchase_orders("503-1")) == 1
    assert ctx.repo.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1
