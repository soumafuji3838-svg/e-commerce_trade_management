import csv
import json
from datetime import datetime

import pytest

from dropship.adapters.amazon.mock import order_from_dict
from dropship.adapters.suppliers.csv_adapter import CsvAdapter
from dropship.adapters.suppliers.manual import ManualAdapter
from dropship.domain.status import Status
from dropship.services import place_orders as ps
from dropship.services import review
from dropship.services.fetch_orders import fetch_orders
from dropship.services.precheck import precheck_orders
from tests.helpers import make_ctx, order_dict


@pytest.fixture
def ctx(settings, fixtures_dir, tmp_path, monkeypatch):
    s = settings.__class__(**{**settings.__dict__, "paths": {**settings.paths, "outbox": tmp_path / "outbox"}})
    c = make_ctx(s, fixtures_dir, [order_dict("503-1"), order_dict("503-2", address=False, buyer="b2")])
    c.repo.add_snapshot(sku="NICOTT-KB-3SET", observed_at=datetime.fromisoformat("2027-01-06T09:00:00+09:00"),
                        source="csv", sale_status="on_sale", quantity=None, wholesale_price_incl_tax=1000)
    return c


def adapters(ctx):
    return {"manual": ManualAdapter(), "csv": CsvAdapter(ctx.settings.paths["outbox"] / "csv",
                                                         lambda oid: ps.load_address(ctx, oid))}


def run(ctx):
    fetch_orders(ctx)
    precheck_orders(ctx)
    return ps.place_orders(ctx, adapters(ctx))


def test_manual_flow_and_compliance(ctx):
    r = run(ctx)
    assert sorted(r.awaiting_manual) == ["503-1", "503-2"]
    po = ctx.repo.get_purchase_orders("503-1")[0]
    payload = json.loads(po["payload_json"])
    # 規約対応：送り主は自社名・同梱物なしの指示が必ず入る
    assert po["ship_from_name"] == "SFデリバリー" and po["no_inserts"] == 1
    assert any("同梱しない" in x for x in payload["instructions"])
    assert any("SFデリバリー" in x for x in payload["instructions"])
    # セット内訳: 1個×3セット
    assert payload["lines"] == [{"code": "KN-0001", "qty": 3}]
    # 発注一覧に個人情報は書かない
    text = r.manual_list.read_text(encoding="utf-8-sig")
    assert "テスト" not in text and "100-0001" not in text
    rows = list(csv.DictReader(r.manual_list.open(encoding="utf-8-sig")))
    by_id = {x["注文ID"]: x for x in rows}
    assert by_id["503-2"]["住所の確認方法"] == "セラーセントラルの注文詳細で確認（北海道・沖縄・離島なら発注しない）"
    assert "dropship po address" in by_id["503-1"]["住所の確認方法"]
    assert r.manual_list.name.startswith("DRYRUN_")


def test_no_double_order(ctx):
    run(ctx)
    r2 = ps.place_orders(ctx, adapters(ctx))
    assert r2.awaiting_manual == []
    assert len(ctx.repo.get_purchase_orders("503-1")) == 1
    ps.mark_placed(ctx, "503-1", supplier_ref="NS-123", by="運用者A")
    assert ctx.repo.get_order("503-1")["status"] == Status.ORDERED
    with pytest.raises(ValueError):
        ps.mark_placed(ctx, "503-1", supplier_ref="NS-123", by="運用者A")  # 二重記録しない
    trail = ctx.repo.audit_trail("order", "503-1")
    assert trail[-1]["actor"] == "運用者A"


def test_cancel_while_awaiting_manual(ctx):
    run(ctx)
    ctx.amazon.orders = [order_from_dict(order_dict("503-1", status="Canceled"))]
    ctx.repo.kv_set("orders.last_fetch", "2027-01-01T00:00:00+00:00")
    fetch_orders(ctx)
    assert ctx.repo.get_order("503-1")["status"] == Status.CANCELLED
    assert ctx.repo.get_purchase_orders("503-1")[0]["status"] == "cancelled"
    assert any("発注しないでください" in " ".join(lines) for _, _, lines in ctx.notifier.sent)
    path = ps.write_manual_list(ctx)
    assert "503-1" not in path.read_text(encoding="utf-8-sig")


def test_cancel_after_order(ctx):
    run(ctx)
    ps.mark_placed(ctx, "503-1", supplier_ref="NS-1", by="運用者A")
    ctx.amazon.orders = [order_from_dict(order_dict("503-1", status="Canceled"))]
    ctx.repo.kv_set("orders.last_fetch", "2027-01-01T00:00:00+00:00")
    fetch_orders(ctx)
    assert ctx.repo.get_order("503-1")["status"] == Status.CANCEL_AFTER_ORDER
    assert [i.order_id for i in review.list_reviews(ctx)] == ["503-1"]


def test_csv_adapter_writes_private_file(ctx):
    import os
    import stat

    from dataclasses import replace
    sup = replace(ctx.settings.suppliers["kaneishi"], order_method="csv")
    ctx.settings = ctx.settings.__class__(**{**ctx.settings.__dict__, "suppliers": {"kaneishi": sup}})
    r = run(ctx)
    assert r.awaiting_manual == ["503-1"]
    assert "503-2" in r.failed  # 住所なしではCSVを作れない → 要確認
    assert ctx.repo.get_order("503-2")["status"] == Status.NEEDS_REVIEW
    path = ctx.settings.paths["outbox"] / "csv" / "DRYRUN_kaneishi_503-1.csv"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    content = path.read_text(encoding="cp932")
    assert "SFデリバリー" in content and "同梱しない" in content


def test_review_approve_then_order(ctx):
    ctx.amazon.orders = [order_from_dict(order_dict("503-9", price=5690, total=25000))]
    fetch_orders(ctx)
    precheck_orders(ctx)
    assert ctx.repo.get_order("503-9")["status"] == Status.NEEDS_REVIEW  # 高額
    items = review.list_reviews(ctx)
    assert "高額" in items[0].reasons[0]
    review.approve(ctx, "503-9", by="運用者A", note="常連のため")
    r = ps.place_orders(ctx, adapters(ctx))
    assert r.awaiting_manual == ["503-9"]
