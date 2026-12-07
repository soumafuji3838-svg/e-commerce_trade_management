"""出荷期限アラート：期限の前日になっても追跡番号がない注文を通知する。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..domain.status import LABELS, Status
from .context import Context

WATCH = (Status.FETCHED, Status.NEEDS_REVIEW, Status.CHECKED_OK, Status.AWAITING_MANUAL_ORDER, Status.ORDERED)


@dataclass
class AlertResult:
    overdue: list[str] = field(default_factory=list)   # 期限切れ
    today: list[str] = field(default_factory=list)     # 今日が期限
    tomorrow: list[str] = field(default_factory=list)  # 明日が期限


def deadline_alerts(ctx: Context) -> AlertResult:
    res = AlertResult()
    today = ctx.now_local().date()
    lines: list[str] = []
    for row in ctx.repo.orders_in(*WATCH):
        if not row["ship_by"]:
            continue
        due = datetime.fromisoformat(row["ship_by"]).astimezone(ctx.tz)
        d = due.date()
        if d < today or (d == today and due < ctx.now_local()):
            bucket, label = res.overdue, "🔴期限切れ"
        elif d == today:
            bucket, label = res.today, "🟠今日まで"
        elif d == today + timedelta(days=1):
            bucket, label = res.tomorrow, "🟡明日まで"
        else:
            continue
        oid = row["amazon_order_id"]
        bucket.append(oid)
        lines.append(f"{label} {oid}  期限 {due:%m/%d %H:%M}  現在: {LABELS[Status(row['status'])]}")
    if lines:
        level = "error" if res.overdue or res.today else "warning"
        lines.append("仕入先に発送状況を確認し、追跡番号が分かったら登録してください。")
        ctx.notifier.send(f"追跡番号が未登録で出荷期限が近い注文が{len(lines) - 1}件あります", lines, level=level)
    return res
