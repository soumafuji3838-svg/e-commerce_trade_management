from dropship.adapters.amazon.mock import order_from_dict
from dropship.domain.status import Status
from dropship.infra.crypto import decrypt_json
from dropship.services.fetch_orders import fetch_orders
from tests.helpers import make_ctx, order_dict


def test_fetch_is_idempotent(settings, fixtures_dir):
    ctx = make_ctx(settings, fixtures_dir)
    r1 = fetch_orders(ctx)
    assert sorted(r1.new) == ["503-0000001-0000001", "503-0000002-0000002", "503-0000003-0000003"]
    assert r1.skipped == ["503-0000004-0000004"]  # FBA は対象外
    r2 = fetch_orders(ctx)
    assert r2.new == [] and len(r2.updated) == 3
    n = ctx.repo.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    assert n == 3
    assert ctx.repo.get_order("503-0000003-0000003")["status"] == Status.WAITING_PAYMENT


def test_pii_is_encrypted_and_region_set(settings, fixtures_dir):
    ctx = make_ctx(settings, fixtures_dir)
    fetch_orders(ctx)
    row = ctx.repo.get_order("503-0000001-0000001")
    assert row["region"] == "honshu" and row["pii_status"] == "stored"
    enc = ctx.repo.get_pii("503-0000001-0000001")
    assert "テスト".encode() not in enc
    assert decrypt_json(enc)["postal_code"] == "100-0001"
    # 住所なし（ロール未承認）
    assert ctx.repo.get_order("503-0000003-0000003")["pii_status"] == "none"
    # 監査ログに個人情報が入っていない
    for r in ctx.repo.conn.execute("SELECT detail_json FROM audit_logs"):
        assert "テスト" not in r[0] and "100-0001" not in r[0]


def test_payment_confirmed_and_cancel(settings, fixtures_dir):
    o = order_dict("503-1", status="Pending")
    ctx = make_ctx(settings, fixtures_dir, [o])
    fetch_orders(ctx)
    assert ctx.repo.get_order("503-1")["status"] == Status.WAITING_PAYMENT
    ctx.amazon.orders = [order_from_dict(order_dict("503-1", status="Unshipped"))]
    ctx.repo.kv_set("orders.last_fetch", "2027-01-01T00:00:00+00:00")
    fetch_orders(ctx)
    assert ctx.repo.get_order("503-1")["status"] == Status.FETCHED
    ctx.amazon.orders = [order_from_dict(order_dict("503-1", status="Canceled"))]
    ctx.repo.kv_set("orders.last_fetch", "2027-01-01T00:00:00+00:00")
    fetch_orders(ctx)
    assert ctx.repo.get_order("503-1")["status"] == Status.CANCELLED


def test_audit_log_is_append_only(settings, fixtures_dir):
    import sqlite3

    import pytest

    ctx = make_ctx(settings, fixtures_dir)
    fetch_orders(ctx)
    with pytest.raises(sqlite3.IntegrityError):
        ctx.repo.conn.execute("DELETE FROM audit_logs")
