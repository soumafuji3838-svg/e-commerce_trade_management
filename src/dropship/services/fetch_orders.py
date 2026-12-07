"""① 注文取得：Amazon から注文を取り、冪等に保存する。"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..domain.region import UNKNOWN, classify_region
from ..domain.status import Status, status_on_amazon_cancel
from ..infra.crypto import encrypt_json
from ..infra.hashing import pii_hash
from .context import Context

log = logging.getLogger(__name__)
KV_LAST_FETCH = "orders.last_fetch"


@dataclass
class FetchResult:
    new: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def fetch_orders(ctx: Context, *, initial_lookback_days: int = 7) -> FetchResult:
    s = ctx.settings
    started = ctx.now()
    last = ctx.repo.kv_get(KV_LAST_FETCH)
    since = (datetime.fromisoformat(last) if last else started - timedelta(days=initial_lookback_days))
    since -= timedelta(minutes=s.fetch_overlap_minutes)

    res = FetchResult()
    try:
        orders = ctx.amazon.search_orders(since)
    except Exception as e:  # noqa: BLE001  API障害：取得時刻を進めず次回やり直す
        log.exception("注文一覧の取得に失敗")
        res.errors.append(f"注文一覧の取得に失敗: {type(e).__name__}")
        ctx.notifier.send("Amazonから注文を取得できませんでした（次回の実行で再取得します）", res.errors,
                          level="error")
        return res
    for o in orders:
        try:
            if o.fulfillment_channel != "MFN":
                res.skipped.append(o.amazon_order_id)
                continue
            addr = o.address
            region = classify_region(addr.postal_code, addr.state, s.remote_island_postal_prefixes) if addr else UNKNOWN
            buyer_hash = pii_hash(o.buyer_key)
            address_hash = pii_hash((addr.postal_code + "".join(addr.address_lines)) if addr else None)
            is_new, row = ctx.repo.upsert_order(o, region=region, buyer_hash=buyer_hash, address_hash=address_hash,
                                                pii_status="stored" if addr else "none")
            if addr and row["pii_status"] != "purged":
                ctx.repo.save_pii(o.amazon_order_id, encrypt_json({
                    "name": addr.name, "postal_code": addr.postal_code, "state": addr.state,
                    "address_lines": list(addr.address_lines), "phone": addr.phone,
                }))
            (res.new if is_new else res.updated).append(o.amazon_order_id)
            _apply_amazon_status(ctx, o.amazon_order_id, Status(row["status"]), o.amazon_status)
        except Exception as e:  # noqa: BLE001  1件の失敗で全体を止めない
            log.exception("注文 %s の保存に失敗", o.amazon_order_id)
            res.errors.append(f"{o.amazon_order_id}: {type(e).__name__}: {e}")

    if not res.errors:
        ctx.repo.kv_set(KV_LAST_FETCH, started.isoformat())
    else:
        ctx.notifier.send("注文取得でエラーがありました（次回再取得します）", res.errors, level="error")
    return res


def _apply_amazon_status(ctx: Context, order_id: str, current: Status, amazon_status: str) -> None:
    if amazon_status == "Canceled":
        dst = status_on_amazon_cancel(current)
        if dst:
            ctx.repo.set_status(order_id, dst, reason="Amazon側でキャンセル")
            for po in ctx.repo.get_purchase_orders(order_id):
                if po["status"] == "prepared":
                    ctx.repo.update_purchase_order(po["id"], status="cancelled")
                    ctx.notifier.send("発注待ちの注文がキャンセルされました", [
                        f"注文ID: {order_id}", "仕入先サイトで発注しないでください（発注済みなら仕入先へ取消連絡）。",
                    ], level="warning")
            if dst == Status.CANCEL_AFTER_ORDER:
                ctx.notifier.send("発注済みの注文がキャンセルされました", [
                    f"注文ID: {order_id}", "仕入先へのキャンセル連絡・受取拒否の手配をしてください。",
                ], level="warning")
        elif current in (Status.SHIPPED, Status.SHIP_CONFIRMED, Status.COMPLETED):
            ctx.repo.audit("order", order_id, "amazon_cancel_after_ship", {"note": "返品として手動対応"})
        return
    if amazon_status == "Pending" and current == Status.FETCHED:
        ctx.repo.set_status(order_id, Status.WAITING_PAYMENT, reason="Amazon側が支払待ち（Pending）")
    elif amazon_status in ("Unshipped", "PartiallyShipped") and current == Status.WAITING_PAYMENT:
        ctx.repo.set_status(order_id, Status.FETCHED, reason="支払いが確定した")
