"""SQLite リポジトリ。SQL はこのファイルにだけ書く。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ..domain.models import Order
from ..domain.status import Status, assert_transition

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  amazon_order_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  amazon_status TEXT NOT NULL,
  fulfillment_channel TEXT NOT NULL,
  purchased_at TEXT NOT NULL,
  last_updated_at TEXT NOT NULL,
  ship_by TEXT,
  deliver_by TEXT,
  order_total INTEGER NOT NULL,
  shipping_charged INTEGER NOT NULL DEFAULT 0,
  region TEXT NOT NULL DEFAULT 'unknown',
  buyer_hash TEXT,
  address_hash TEXT,
  is_gift INTEGER NOT NULL DEFAULT 0,
  has_delivery_preference INTEGER NOT NULL DEFAULT 0,
  pii_status TEXT NOT NULL DEFAULT 'none',
  delivered_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_buyer ON orders(buyer_hash, purchased_at);
CREATE INDEX IF NOT EXISTS idx_orders_addr ON orders(address_hash, purchased_at);

CREATE TABLE IF NOT EXISTS order_items (
  amazon_order_id TEXT NOT NULL REFERENCES orders(amazon_order_id),
  order_item_id TEXT NOT NULL,
  sku TEXT NOT NULL,
  asin TEXT,
  quantity INTEGER NOT NULL,
  item_price INTEGER NOT NULL,
  item_tax INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (amazon_order_id, order_item_id)
);

CREATE TABLE IF NOT EXISTS order_pii (
  amazon_order_id TEXT PRIMARY KEY REFERENCES orders(amazon_order_id),
  encrypted_payload BLOB NOT NULL,
  purge_after TEXT
);

CREATE TABLE IF NOT EXISTS check_results (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  amazon_order_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  check_name TEXT NOT NULL,
  passed INTEGER NOT NULL,
  reason TEXT NOT NULL,
  values_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checks_order ON check_results(amazon_order_id);

CREATE TABLE IF NOT EXISTS purchase_orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  amazon_order_id TEXT NOT NULL,
  supplier_id TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  method TEXT NOT NULL,
  status TEXT NOT NULL,           -- prepared / placed / failed / cancelled
  payload_json TEXT NOT NULL,     -- 発注内容（個人情報は含めない）
  ship_from_name TEXT NOT NULL,
  no_inserts INTEGER NOT NULL DEFAULT 1,
  supplier_ref TEXT,
  placed_at TEXT,
  placed_by TEXT,
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shipments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  purchase_order_id INTEGER NOT NULL REFERENCES purchase_orders(id),
  amazon_order_id TEXT NOT NULL,
  carrier_id TEXT NOT NULL,
  tracking_number TEXT NOT NULL,
  shipped_at TEXT NOT NULL,
  confirm_state TEXT NOT NULL DEFAULT 'pending',  -- pending / sending / confirmed / failed
  amazon_confirmed_at TEXT,
  confirm_attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (purchase_order_id, tracking_number)
);

CREATE TABLE IF NOT EXISTS supplier_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sku TEXT NOT NULL,
  observed_at TEXT NOT NULL,
  source TEXT NOT NULL,
  sale_status TEXT NOT NULL,       -- on_sale / check / discontinued
  quantity INTEGER,
  wholesale_price_incl_tax INTEGER
);
CREATE INDEX IF NOT EXISTS idx_snap_sku ON supplier_snapshots(sku, observed_at);

CREATE TABLE IF NOT EXISTS listing_state (
  sku TEXT PRIMARY KEY,
  last_sent_quantity INTEGER,
  paused_reason TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS listing_drafts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sku TEXT NOT NULL,
  version INTEGER NOT NULL,
  title TEXT NOT NULL,
  bullets_json TEXT NOT NULL,
  description TEXT NOT NULL,
  computed_price INTEGER,
  check_report_json TEXT NOT NULL,
  status TEXT NOT NULL,            -- draft / approved / rejected / published
  approved_by TEXT,
  approved_at TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (sku, version)
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  run_id TEXT NOT NULL,
  actor TEXT NOT NULL,
  entity TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  action TEXT NOT NULL,
  from_status TEXT,
  to_status TEXT,
  detail_json TEXT NOT NULL,
  dry_run INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity, entity_id);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;

CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime | None) -> str | None:
    """DBには常にUTCで保存する（文字列の大小比較で期間を絞り込めるように）。"""
    if d is None:
        return None
    if d.tzinfo is None:
        raise ValueError("タイムゾーンのない日時は保存できません")
    return d.astimezone(timezone.utc).isoformat()


class Repository:
    def __init__(self, path: Path | str, *, dry_run: bool, run_id: str, actor: str = "system"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.dry_run = dry_run
        self.run_id = run_id
        self.actor = actor

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    # ---------- 監査ログ ----------
    def audit(self, entity: str, entity_id: str, action: str, detail: dict[str, Any] | None = None,
              from_status: str | None = None, to_status: str | None = None, actor: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO audit_logs(at, run_id, actor, entity, entity_id, action, from_status, to_status, detail_json, dry_run)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (_iso(utcnow()), self.run_id, actor or self.actor, entity, entity_id, action, from_status, to_status,
             json.dumps(detail or {}, ensure_ascii=False, default=str), int(self.dry_run)),
        )

    def audit_trail(self, entity: str, entity_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM audit_logs WHERE entity=? AND entity_id=? ORDER BY id", (entity, entity_id)
        ).fetchall()

    # ---------- kv ----------
    def kv_get(self, key: str) -> str | None:
        r = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return r["value"] if r else None

    def kv_set(self, key: str, value: str) -> None:
        self.conn.execute("INSERT INTO kv(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          (key, value))

    # ---------- 注文 ----------
    def upsert_order(self, o: Order, *, region: str, buyer_hash: str | None, address_hash: str | None,
                     pii_status: str) -> tuple[bool, sqlite3.Row]:
        """新規なら FETCHED で登録し (True, row)。既存なら Amazon 側の情報だけ更新して (False, row)。"""
        now = _iso(utcnow())
        with self.tx() as c:
            cur = c.execute("SELECT * FROM orders WHERE amazon_order_id=?", (o.amazon_order_id,)).fetchone()
            if cur is None:
                c.execute(
                    "INSERT INTO orders(amazon_order_id, status, amazon_status, fulfillment_channel, purchased_at,"
                    " last_updated_at, ship_by, deliver_by, order_total, shipping_charged, region, buyer_hash,"
                    " address_hash, is_gift, has_delivery_preference, pii_status, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (o.amazon_order_id, Status.FETCHED, o.amazon_status, o.fulfillment_channel, _iso(o.purchased_at),
                     _iso(o.last_updated_at), _iso(o.ship_by), _iso(o.deliver_by), o.order_total, o.shipping_charged,
                     region, buyer_hash, address_hash, int(o.is_gift), int(o.has_delivery_preference), pii_status,
                     now, now),
                )
                for it in o.items:
                    c.execute(
                        "INSERT INTO order_items(amazon_order_id, order_item_id, sku, asin, quantity, item_price, item_tax)"
                        " VALUES (?,?,?,?,?,?,?)",
                        (o.amazon_order_id, it.order_item_id, it.sku, it.asin, it.quantity, it.item_price, it.item_tax),
                    )
                self.audit("order", o.amazon_order_id, "fetched",
                           {"amazon_status": o.amazon_status, "items": len(o.items), "region": region,
                            "pii_status": pii_status}, to_status=Status.FETCHED)
                is_new = True
            else:
                c.execute(
                    "UPDATE orders SET amazon_status=?, last_updated_at=?, ship_by=COALESCE(?, ship_by),"
                    " deliver_by=COALESCE(?, deliver_by), updated_at=?, version=version+1 WHERE amazon_order_id=?",
                    (o.amazon_status, _iso(o.last_updated_at), _iso(o.ship_by), _iso(o.deliver_by), now,
                     o.amazon_order_id),
                )
                if cur["amazon_status"] != o.amazon_status:
                    self.audit("order", o.amazon_order_id, "amazon_status_changed",
                               {"from": cur["amazon_status"], "to": o.amazon_status})
                is_new = False
            row = c.execute("SELECT * FROM orders WHERE amazon_order_id=?", (o.amazon_order_id,)).fetchone()
        return is_new, row

    def get_order(self, order_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM orders WHERE amazon_order_id=?", (order_id,)).fetchone()

    def get_items(self, order_id: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM order_items WHERE amazon_order_id=? ORDER BY order_item_id",
                                 (order_id,)).fetchall()

    def orders_in(self, *statuses: str) -> list[sqlite3.Row]:
        q = ",".join("?" * len(statuses))
        return self.conn.execute(f"SELECT * FROM orders WHERE status IN ({q}) ORDER BY purchased_at", statuses).fetchall()

    def set_status(self, order_id: str, new: Status, *, reason: str, detail: dict[str, Any] | None = None,
                   actor: str | None = None) -> None:
        with self.tx() as c:
            row = c.execute("SELECT status FROM orders WHERE amazon_order_id=?", (order_id,)).fetchone()
            if row is None:
                raise KeyError(order_id)
            cur = Status(row["status"])
            assert_transition(cur, new)
            c.execute("UPDATE orders SET status=?, updated_at=?, version=version+1 WHERE amazon_order_id=?",
                      (new, _iso(utcnow()), order_id))
            self.audit("order", order_id, "status_changed", {"reason": reason, **(detail or {})},
                       from_status=cur, to_status=new, actor=actor)

    def set_region(self, order_id: str, region: str) -> None:
        self.conn.execute("UPDATE orders SET region=?, updated_at=? WHERE amazon_order_id=?",
                          (region, _iso(utcnow()), order_id))

    def orders_purchased_between(self, start: datetime, end: datetime) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM orders WHERE purchased_at>=? AND purchased_at<? ORDER BY purchased_at",
                                 (_iso(start), _iso(end))).fetchall()

    def count_audit(self, action: str, to_status: str, start: datetime, end: datetime) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE action=? AND to_status=? AND at>=? AND at<?",
            (action, to_status, _iso(start), _iso(end))).fetchone()[0]

    def count_recent_orders(self, column: str, value: str, since: datetime, until: datetime, exclude_id: str) -> int:
        """since〜until に注文された、同じ購入者（または住所）の他の注文数。"""
        if column not in ("buyer_hash", "address_hash"):
            raise ValueError(column)
        r = self.conn.execute(
            f"SELECT COUNT(*) AS n FROM orders WHERE {column}=? AND purchased_at>=? AND purchased_at<=?"
            " AND amazon_order_id<>? AND status<>'CANCELLED'",
            (value, _iso(since), _iso(until), exclude_id),
        ).fetchone()
        return int(r["n"])

    # ---------- 個人情報 ----------
    def save_pii(self, order_id: str, encrypted: bytes) -> None:
        self.conn.execute(
            "INSERT INTO order_pii(amazon_order_id, encrypted_payload) VALUES(?,?)"
            " ON CONFLICT(amazon_order_id) DO UPDATE SET encrypted_payload=excluded.encrypted_payload",
            (order_id, encrypted),
        )

    def get_pii(self, order_id: str) -> bytes | None:
        r = self.conn.execute("SELECT encrypted_payload FROM order_pii WHERE amazon_order_id=?", (order_id,)).fetchone()
        return r["encrypted_payload"] if r else None

    def set_pii_purge_after(self, order_id: str, purge_after: datetime) -> None:
        self.conn.execute("UPDATE order_pii SET purge_after=? WHERE amazon_order_id=?", (_iso(purge_after), order_id))

    def purge_expired_pii(self, now: datetime) -> list[str]:
        with self.tx() as c:
            ids = [r["amazon_order_id"] for r in c.execute(
                "SELECT amazon_order_id FROM order_pii WHERE purge_after IS NOT NULL AND purge_after<=?",
                (_iso(now),)).fetchall()]
            for oid in ids:
                c.execute("DELETE FROM order_pii WHERE amazon_order_id=?", (oid,))
                c.execute("UPDATE orders SET pii_status='purged', updated_at=? WHERE amazon_order_id=?",
                          (_iso(now), oid))
                self.audit("order", oid, "pii_purged", {})
        return ids

    # ---------- 判定結果 ----------
    def add_check_results(self, order_id: str, results: list[Any]) -> None:
        now = _iso(utcnow())
        with self.tx() as c:
            for r in results:
                c.execute(
                    "INSERT INTO check_results(amazon_order_id, run_id, check_name, passed, reason, values_json, created_at)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (order_id, self.run_id, r.name, int(r.passed), r.reason,
                     json.dumps(r.values, ensure_ascii=False, default=str), now),
                )

    def latest_check_results(self, order_id: str) -> list[sqlite3.Row]:
        r = self.conn.execute("SELECT run_id FROM check_results WHERE amazon_order_id=? ORDER BY id DESC LIMIT 1",
                              (order_id,)).fetchone()
        if not r:
            return []
        return self.conn.execute("SELECT * FROM check_results WHERE amazon_order_id=? AND run_id=? ORDER BY id",
                                 (order_id, r["run_id"])).fetchall()

    # ---------- 発注 ----------
    def create_purchase_order(self, *, order_id: str, supplier_id: str, method: str, payload: dict[str, Any],
                              ship_from_name: str) -> tuple[sqlite3.Row, bool]:
        """idempotency_key で一意。すでにあれば (既存行, False)。"""
        key = f"{order_id}:{supplier_id}"
        now = _iso(utcnow())
        with self.tx() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO purchase_orders(amazon_order_id, supplier_id, idempotency_key, method, status,"
                " payload_json, ship_from_name, no_inserts, created_at, updated_at) VALUES (?,?,?,?,?,?,?,1,?,?)",
                (order_id, supplier_id, key, method, "prepared", json.dumps(payload, ensure_ascii=False),
                 ship_from_name, now, now),
            )
            created = cur.rowcount == 1
            row = c.execute("SELECT * FROM purchase_orders WHERE idempotency_key=?", (key,)).fetchone()
            if created:
                self.audit("order", order_id, "po_prepared", {"po_id": row["id"], "supplier": supplier_id,
                                                              "method": method})
        return row, created

    def get_purchase_orders(self, order_id: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM purchase_orders WHERE amazon_order_id=? ORDER BY id",
                                 (order_id,)).fetchall()

    def update_purchase_order(self, po_id: int, *, status: str, supplier_ref: str | None = None,
                              placed_by: str | None = None, error: str | None = None) -> None:
        now = _iso(utcnow())
        self.conn.execute(
            "UPDATE purchase_orders SET status=?, supplier_ref=COALESCE(?, supplier_ref),"
            " placed_at=CASE WHEN ?='placed' THEN ? ELSE placed_at END, placed_by=COALESCE(?, placed_by),"
            " last_error=?, updated_at=? WHERE id=?",
            (status, supplier_ref, status, now, placed_by, error, now, po_id),
        )

    # ---------- 出荷 ----------
    def add_shipment(self, *, purchase_order_id: int, order_id: str, carrier_id: str, tracking_number: str,
                     shipped_at: datetime) -> bool:
        """追跡番号を登録。同じ発注×追跡番号がすでにあれば False。"""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO shipments(purchase_order_id, amazon_order_id, carrier_id, tracking_number,"
            " shipped_at, created_at) VALUES (?,?,?,?,?,?)",
            (purchase_order_id, order_id, carrier_id, tracking_number, _iso(shipped_at), _iso(utcnow())),
        )
        if cur.rowcount == 1:
            self.audit("order", order_id, "tracking_imported", {"carrier": carrier_id,
                                                                "tracking_last4": tracking_number[-4:]})
            return True
        return False

    def shipments_to_confirm(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM shipments WHERE confirm_state IN ('pending','failed','sending') ORDER BY id").fetchall()

    def get_shipments(self, order_id: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM shipments WHERE amazon_order_id=? ORDER BY id", (order_id,)).fetchall()

    def update_shipment(self, shipment_id: int, *, state: str, error: str | None = None,
                        count_attempt: bool = False) -> None:
        self.conn.execute(
            "UPDATE shipments SET confirm_state=?, last_error=?, confirm_attempts=confirm_attempts+?,"
            " amazon_confirmed_at=CASE WHEN ?='confirmed' THEN ? ELSE amazon_confirmed_at END WHERE id=?",
            (state, error, int(count_attempt), state, _iso(utcnow()), shipment_id),
        )

    # ---------- スナップショット ----------
    def add_snapshot(self, *, sku: str, observed_at: datetime, source: str, sale_status: str,
                     quantity: int | None, wholesale_price_incl_tax: int | None) -> None:
        self.conn.execute(
            "INSERT INTO supplier_snapshots(sku, observed_at, source, sale_status, quantity, wholesale_price_incl_tax)"
            " VALUES (?,?,?,?,?,?)",
            (sku, _iso(observed_at), source, sale_status, quantity, wholesale_price_incl_tax),
        )

    def latest_snapshot(self, sku: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM supplier_snapshots WHERE sku=? ORDER BY observed_at DESC, id DESC LIMIT 1", (sku,)
        ).fetchone()

    # ---------- 出品の在庫状態 ----------
    def get_listing_state(self, sku: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM listing_state WHERE sku=?", (sku,)).fetchone()

    def set_listing_state(self, sku: str, *, quantity: int, paused_reason: str | None) -> None:
        self.conn.execute(
            "INSERT INTO listing_state(sku, last_sent_quantity, paused_reason, updated_at) VALUES (?,?,?,?)"
            " ON CONFLICT(sku) DO UPDATE SET last_sent_quantity=excluded.last_sent_quantity,"
            " paused_reason=excluded.paused_reason, updated_at=excluded.updated_at",
            (sku, quantity, paused_reason, _iso(utcnow())),
        )

    # ---------- 出品文言の下書き ----------
    def insert_listing_draft(self, *, sku: str, title: str, bullets: list[str], description: str,
                             price: int | None, report: dict) -> int:
        with self.tx() as c:
            r = c.execute("SELECT MAX(version) AS v FROM listing_drafts WHERE sku=?", (sku,)).fetchone()
            version = (r["v"] or 0) + 1
            c.execute(
                "INSERT INTO listing_drafts(sku, version, title, bullets_json, description, computed_price,"
                " check_report_json, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (sku, version, title, json.dumps(bullets, ensure_ascii=False), description, price,
                 json.dumps(report, ensure_ascii=False), "draft", _iso(utcnow())),
            )
        return version

    def latest_listing_draft(self, sku: str, status: str | None = None) -> sqlite3.Row | None:
        q = "SELECT * FROM listing_drafts WHERE sku=?" + (" AND status=?" if status else "")
        q += " ORDER BY version DESC LIMIT 1"
        return self.conn.execute(q, (sku, status) if status else (sku,)).fetchone()

    def set_listing_draft_status(self, draft_id: int, status: str, *, approved_by: str | None = None) -> None:
        self.conn.execute(
            "UPDATE listing_drafts SET status=?, approved_by=COALESCE(?, approved_by),"
            " approved_at=CASE WHEN ?='approved' THEN ? ELSE approved_at END WHERE id=?",
            (status, approved_by, status, _iso(utcnow()), draft_id),
        )
