"""②③ SKU対応付けと発注前チェック。FETCHED の注文を CHECKED_OK か NEEDS_REVIEW にする。"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..domain.checks import CHECK_LABELS, CheckInput, ItemView, Snapshot, run_checks
from ..domain.status import Status
from .context import Context

log = logging.getLogger(__name__)


@dataclass
class PrecheckResult:
    ok: list[str] = field(default_factory=list)
    review: dict[str, list[str]] = field(default_factory=dict)  # 注文ID → NG理由


def _snapshot(ctx: Context, sku: str) -> Snapshot | None:
    r = ctx.repo.latest_snapshot(sku)
    if not r:
        return None
    return Snapshot(datetime.fromisoformat(r["observed_at"]).astimezone(ctx.tz), r["sale_status"], r["quantity"])


def build_input(ctx: Context, row) -> CheckInput:
    s = ctx.settings
    oid = row["amazon_order_id"]
    items = tuple(ItemView(i["sku"], i["quantity"], i["item_price"]) for i in ctx.repo.get_items(oid))
    purchased = datetime.fromisoformat(row["purchased_at"])
    # 前後 window 時間を見る（同じ取得タイミングで届いた連続注文はすべて要確認にする）
    win = timedelta(hours=s.repeat_window_hours)
    since, until = purchased - win, purchased + win
    same_buyer = ctx.repo.count_recent_orders("buyer_hash", row["buyer_hash"], since, until, oid) if row["buyer_hash"] else 0
    same_addr = ctx.repo.count_recent_orders("address_hash", row["address_hash"], since, until, oid) if row["address_hash"] else 0
    return CheckInput(
        order_id=oid,
        now_local=ctx.now_local(),
        ship_by=datetime.fromisoformat(row["ship_by"]) if row["ship_by"] else None,
        order_total=row["order_total"],
        shipping_charged=row["shipping_charged"],
        region=row["region"],
        pii_available=row["pii_status"] == "stored",
        is_gift=bool(row["is_gift"]),
        has_delivery_preference=bool(row["has_delivery_preference"]),
        items=items,
        skus=ctx.skus,
        suppliers=s.suppliers,
        snapshots={i.sku: _snapshot(ctx, i.sku) for i in items},
        recent_same_buyer=same_buyer,
        recent_same_address=same_addr,
        settings=s,
    )


def precheck_orders(ctx: Context) -> PrecheckResult:
    res = PrecheckResult()
    for row in ctx.repo.orders_in(Status.FETCHED):
        oid = row["amazon_order_id"]
        if row["amazon_status"] not in ("Unshipped", "PartiallyShipped"):
            continue
        try:
            results = run_checks(build_input(ctx, row))
            ctx.repo.add_check_results(oid, results)
            failed = [r for r in results if not r.passed]
            summary = {r.name: ("OK" if r.passed else r.reason) for r in results}
            if failed:
                reasons = [f"{CHECK_LABELS.get(r.name, r.name)}: {r.reason}" for r in failed]
                ctx.repo.set_status(oid, Status.NEEDS_REVIEW, reason="発注前チェックNG", detail={"checks": summary})
                res.review[oid] = reasons
            else:
                ctx.repo.set_status(oid, Status.CHECKED_OK, reason="発注前チェックOK", detail={"checks": summary})
                res.ok.append(oid)
        except Exception as e:  # noqa: BLE001
            log.exception("注文 %s のチェックに失敗", oid)
            reason = f"チェック処理でエラー: {type(e).__name__}"
            try:
                ctx.repo.set_status(oid, Status.NEEDS_REVIEW, reason=reason)
            except Exception:  # noqa: BLE001
                log.exception("要確認への変更にも失敗: %s", oid)
            res.review[oid] = [reason]

    if res.review:
        lines = []
        for oid, reasons in res.review.items():
            lines.append(f"• {oid}")
            lines.extend(f"    - {r}" for r in reasons)
        lines.append("確認方法: dropship review list")
        ctx.notifier.send(f"要確認の注文が{len(res.review)}件あります（自動発注していません）", lines, level="warning")
    return res
