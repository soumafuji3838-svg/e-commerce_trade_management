"""⑦ 日次レポート。個人情報は含めない。"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from ..domain.profit import order_profit
from ..domain.region import HONSHU
from ..domain.status import Status
from .context import Context


@dataclass
class DailyReport:
    day: date
    orders: int = 0
    cancelled: int = 0
    sales: int = 0
    profit: int = 0
    profit_after_reserve: int = 0
    unknown_profit_orders: list[str] = field(default_factory=list)
    ad_cost: int = 0
    needs_review_now: int = 0
    awaiting_manual_now: int = 0
    overdue: list[str] = field(default_factory=list)
    errors: int = 0

    @property
    def margin(self) -> Decimal | None:
        return (Decimal(self.profit) / Decimal(self.sales)) if self.sales else None


def _estimate(ctx: Context, row, reserve_rate: Decimal) -> int | None:
    items = ctx.repo.get_items(row["amazon_order_id"])
    total = 0
    for it in items:
        sku = ctx.skus.get(it["sku"])
        if sku is None or sku.wholesale_price_incl_tax is None:
            return None
        sup = ctx.settings.suppliers[sku.supplier_id]
        table = ctx.settings.fee_tables[sup.fee_table]
        fee = table.get(row["region"], table[HONSHU])
        r = order_profit(item_price=it["item_price"], shipping_charged=row["shipping_charged"] if len(items) == 1 else 0,
                         cost=sku.wholesale_price_incl_tax * sku.units_per_set * it["quantity"], shipping_fee=fee,
                         referral_fee_rate=sku.referral_fee_rate or ctx.settings.default_referral_fee_rate,
                         return_reserve_rate=reserve_rate)
        total += r.profit
    return total


def build_daily_report(ctx: Context, day: date | None = None) -> DailyReport:
    day = day or (ctx.now_local().date() - timedelta(days=1))
    start = datetime.combine(day, time.min, tzinfo=ctx.tz)
    end = start + timedelta(days=1)
    rep = DailyReport(day)
    rows = ctx.repo.orders_purchased_between(start, end)
    for r in rows:
        if r["status"] == Status.CANCELLED:
            rep.cancelled += 1
            continue
        rep.orders += 1
        rep.sales += r["order_total"]
        p = _estimate(ctx, r, ctx.settings.return_reserve_rate)
        p2 = _estimate(ctx, r, ctx.settings.report_return_reserve_rate)
        if p is None:
            rep.unknown_profit_orders.append(r["amazon_order_id"])
        else:
            rep.profit += p
            rep.profit_after_reserve += p2 or 0
    monthly_ad = int(ctx.settings.raw.get("report", {}).get("monthly_ad_cost_jpy", 0))
    rep.ad_cost = round(monthly_ad / calendar.monthrange(day.year, day.month)[1])
    rep.needs_review_now = len(ctx.repo.orders_in(Status.NEEDS_REVIEW, Status.CANCEL_AFTER_ORDER))
    rep.awaiting_manual_now = len(ctx.repo.orders_in(Status.AWAITING_MANUAL_ORDER))
    now = ctx.now()
    for r in ctx.repo.orders_in(Status.FETCHED, Status.NEEDS_REVIEW, Status.CHECKED_OK,
                                Status.AWAITING_MANUAL_ORDER, Status.ORDERED):
        if r["ship_by"] and datetime.fromisoformat(r["ship_by"]) < now:
            rep.overdue.append(r["amazon_order_id"])
    rep.errors = ctx.repo.count_audit("status_changed", Status.NEEDS_REVIEW, start, end)
    return rep


def format_report(rep: DailyReport) -> tuple[str, list[str]]:
    title = f"日次レポート {rep.day:%Y-%m-%d}"
    m = f"{(rep.margin * 100).quantize(Decimal('0.1'))}%" if rep.margin is not None else "—"
    lines = [
        f"受注 {rep.orders}件（キャンセル {rep.cancelled}件）",
        f"売上 {rep.sales:,}円",
        f"推定利益 {rep.profit:,}円（利益率 {m}）",
        f"  返品引当を差し引くと {rep.profit_after_reserve:,}円 / 広告費（日割り）{rep.ad_cost:,}円を引くと "
        f"{rep.profit_after_reserve - rep.ad_cost:,}円",
    ]
    if rep.unknown_profit_orders:
        lines.append(f"  ※卸価格が未入力で利益を計算できない注文 {len(rep.unknown_profit_orders)}件")
    lines += [
        f"要確認（現在） {rep.needs_review_now}件 / 手動発注待ち（現在） {rep.awaiting_manual_now}件",
        f"出荷期限切れ（未出荷） {len(rep.overdue)}件" + (f": {', '.join(rep.overdue)}" if rep.overdue else ""),
        f"前日に要確認になった件数 {rep.errors}件",
    ]
    return title, lines


def send_daily_report(ctx: Context, day: date | None = None) -> DailyReport:
    rep = build_daily_report(ctx, day)
    title, lines = format_report(rep)
    if ctx.dry_run:
        title = "[ドライラン] " + title
    ctx.notifier.send(title, lines, level="error" if rep.overdue else "info")
    return rep
