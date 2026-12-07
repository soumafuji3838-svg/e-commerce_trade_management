"""要確認の注文を人が確認・判断するための操作。"""
from __future__ import annotations

import json
from dataclasses import dataclass

from ..domain.checks import CHECK_LABELS
from ..domain.status import LABELS, Status
from .context import Context


@dataclass
class ReviewItem:
    order_id: str
    status: str
    purchased_at: str
    ship_by: str | None
    order_total: int
    region: str
    reasons: list[str]


def list_reviews(ctx: Context) -> list[ReviewItem]:
    items = []
    for row in ctx.repo.orders_in(Status.NEEDS_REVIEW, Status.CANCEL_AFTER_ORDER):
        oid = row["amazon_order_id"]
        reasons = [f"{CHECK_LABELS.get(r['check_name'], r['check_name'])}: {r['reason']}"
                   for r in ctx.repo.latest_check_results(oid) if not r["passed"]]
        if not reasons:  # チェック以外の理由（発注失敗など）は監査ログの最新理由
            trail = [a for a in ctx.repo.audit_trail("order", oid) if a["action"] == "status_changed"]
            if trail:
                reasons = [json.loads(trail[-1]["detail_json"]).get("reason", "")]
        items.append(ReviewItem(oid, LABELS[Status(row["status"])], row["purchased_at"], row["ship_by"],
                                row["order_total"], row["region"], reasons))
    return items


def approve(ctx: Context, order_id: str, *, by: str, note: str = "") -> None:
    """要確認の注文を、人の判断で発注に進める。"""
    ctx.repo.set_status(order_id, Status.CHECKED_OK, reason="人が承認", detail={"note": note}, actor=by)


def recheck(ctx: Context, order_id: str, *, by: str) -> None:
    """対応表の修正などのあと、もう一度自動チェックにかける。"""
    ctx.repo.set_status(order_id, Status.FETCHED, reason="再チェック", actor=by)


def cancel(ctx: Context, order_id: str, *, by: str, reason: str) -> None:
    """発注しないと決めた（Amazon側のキャンセル手続きはセラーセントラルで行う）。"""
    ctx.repo.set_status(order_id, Status.CANCELLED, reason=f"人がキャンセル判断: {reason}", actor=by)
