"""⑧ 仕入先の在庫・価格を Amazon の出品に反映する。"""
from __future__ import annotations

import csv
import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from ..domain.models import Sku
from ..domain.profit import order_profit, required_sale_price
from ..domain.region import HONSHU
from .context import Context

log = logging.getLogger(__name__)

STATUS_WORDS = {"販売中": "on_sale", "要確認": "check", "販売終了": "discontinued", "欠品": "check",
                "on_sale": "on_sale", "check": "check", "discontinued": "discontinued"}


@dataclass
class StatusImportResult:
    imported: int = 0
    errors: list[str] = field(default_factory=list)


def import_supplier_status_csv(ctx: Context, path: Path) -> StatusImportResult:
    """列: SKU, 販売状況（販売中/要確認/販売終了）, 卸価格（任意）, 在庫数（任意）, 確認日時（任意）"""
    res = StatusImportResult()
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f), start=2):
            sku = (row.get("SKU") or "").strip()
            if not sku:
                continue
            try:
                if sku not in ctx.skus:
                    raise ValueError(f"SKU {sku} は対応表にありません")
                status = STATUS_WORDS.get((row.get("販売状況") or "").strip())
                if status is None:
                    raise ValueError("販売状況は 販売中／要確認／販売終了 のどれかにしてください")
                price = (row.get("卸価格") or "").replace(",", "").replace("円", "").strip()
                qty = (row.get("在庫数") or "").strip()
                when = (row.get("確認日時") or "").strip()
                observed = datetime.fromisoformat(when.replace("/", "-")).replace(tzinfo=ctx.tz) if when else ctx.now()
                ctx.repo.add_snapshot(sku=sku, observed_at=observed, source="csv", sale_status=status,
                                      quantity=int(qty) if qty else None,
                                      wholesale_price_incl_tax=int(price) if price else None)
                res.imported += 1
            except ValueError as e:
                res.errors.append(f"{i}行目: {e}")
    done = Path(path).parent / "processed"
    done.mkdir(exist_ok=True)
    shutil.move(str(path), done / f"{ctx.now_local():%Y%m%d%H%M%S}_{Path(path).name}")
    if res.errors:
        ctx.notifier.send(f"販売状況CSVの取り込みでエラーが{len(res.errors)}件あります", res.errors, level="warning")
    return res


def import_supplier_status_inbox(ctx: Context) -> StatusImportResult:
    total = StatusImportResult()
    for p in sorted(ctx.settings.paths["inbox"].glob("supplier_status*.csv")):
        r = import_supplier_status_csv(ctx, p)
        total.imported += r.imported
        total.errors += r.errors
    return total


@dataclass
class Decision:
    sku: str
    quantity: int
    reason: str            # 在庫数を決めた理由
    margin_alert: str = ""  # 利益率の注意
    price_alert: str = ""   # 卸価格の変更


@dataclass
class SyncResult:
    changed: list[Decision] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)


def _margin_at_list_price(ctx: Context, sku: Sku, wholesale: int) -> Decimal | None:
    if not sku.sale_price:
        return None
    sup = ctx.settings.suppliers[sku.supplier_id]
    fee = ctx.settings.fee_tables[sup.fee_table][HONSHU]
    r = order_profit(item_price=sku.sale_price, shipping_charged=0, cost=wholesale * sku.units_per_set,
                     shipping_fee=fee, referral_fee_rate=sku.referral_fee_rate or ctx.settings.default_referral_fee_rate,
                     return_reserve_rate=ctx.settings.return_reserve_rate)
    return r.margin_rate


def decide(ctx: Context, sku: Sku) -> Decision:
    s = ctx.settings
    sup = s.suppliers.get(sku.supplier_id)
    if not sku.active:
        return Decision(sku.sku, 0, "対応表で出品停止（active=no）")
    if sup is None:
        return Decision(sku.sku, 0, "仕入先の設定がない")
    if sku.listing.get("supplier_status") == "販売終了":
        return Decision(sku.sku, 0, "対応表で仕入先が販売終了")
    snap = ctx.repo.latest_snapshot(sku.sku)
    if snap is None:
        return Decision(sku.sku, 0, "販売状況が未登録")
    observed = datetime.fromisoformat(snap["observed_at"])
    if ctx.now() - observed > timedelta(hours=sup.stock_max_age_hours):
        return Decision(sku.sku, 0, f"販売状況の確認が{sup.stock_max_age_hours}時間より古い")
    if snap["sale_status"] != "on_sale":
        return Decision(sku.sku, 0, {"check": "仕入先で要確認（欠品の可能性）", "discontinued": "仕入先で販売終了"}
                        .get(snap["sale_status"], snap["sale_status"]))

    qty = s.default_listing_quantity
    reason = "販売中"
    if sup.stock_mode == "quantity":
        sets = (snap["quantity"] or 0) // sku.units_per_set
        qty = min(qty, sets)
        reason = f"仕入先在庫{snap['quantity']}個（{sets}セット分）"

    d = Decision(sku.sku, qty, reason)
    wholesale = snap["wholesale_price_incl_tax"] or sku.wholesale_price_incl_tax
    if snap["wholesale_price_incl_tax"] and sku.wholesale_price_incl_tax \
            and snap["wholesale_price_incl_tax"] != sku.wholesale_price_incl_tax:
        new_price = required_sale_price(
            wholesale_price_incl_tax=snap["wholesale_price_incl_tax"], units=sku.units_per_set,
            shipping_fee=s.fee_tables[sup.fee_table][HONSHU],
            referral_fee_rate=sku.referral_fee_rate or s.default_referral_fee_rate,
            target_margin_rate=s.pricing_target_margin_rate, rounding_yen=s.price_rounding_yen)
        d.price_alert = (f"{sku.sku}: 卸価格が {sku.wholesale_price_incl_tax}円 → {snap['wholesale_price_incl_tax']}円 に"
                         f"変わりました。必要販売価格は {new_price}円（現在 {sku.sale_price}円）。対応表を更新してください。")
    if wholesale:
        m = _margin_at_list_price(ctx, sku, wholesale)
        if m is not None and m < s.min_margin_rate:
            pct = (m * 100).quantize(Decimal("0.1"))
            if s.on_margin_breach == "pause_listing":
                d.quantity, d.reason = 0, f"利益率{pct}%が下限未満のため出品停止"
            d.margin_alert = (f"{sku.sku}: 現在価格 {sku.sale_price}円 での利益率が {pct}% です（下限"
                              f"{s.min_margin_rate * 100:.0f}%）。値上げ → セット内容の変更 → 出品停止 の順で検討してください。")
    return d


def sync_listings(ctx: Context) -> SyncResult:
    res = SyncResult()
    for sku in ctx.skus.values():
        try:
            d = decide(ctx, sku)
            for a in (d.price_alert, d.margin_alert):
                if a:
                    res.alerts.append(a)
            state = ctx.repo.get_listing_state(sku.sku)
            last = state["last_sent_quantity"] if state else None
            if last == d.quantity:
                continue
            if not ctx.dry_run:
                ctx.amazon.set_listing_quantity(sku.sku, d.quantity)
                ctx.repo.set_listing_state(sku.sku, quantity=d.quantity,
                                           paused_reason=d.reason if d.quantity == 0 else None)
            ctx.repo.audit("listing", sku.sku, "quantity_changed" if not ctx.dry_run else "quantity_change_dry_run",
                           {"from": last, "to": d.quantity, "reason": d.reason})
            res.changed.append(d)
        except Exception as e:  # noqa: BLE001
            log.exception("SKU %s の在庫同期に失敗", sku.sku)
            res.errors[sku.sku] = f"{type(e).__name__}: {e}"

    lines = []
    for d in res.changed:
        mark = "⛔ 在庫0" if d.quantity == 0 else f"✅ 在庫{d.quantity}"
        lines.append(f"{mark}  {d.sku}（{d.reason}）")
    if lines:
        prefix = "[ドライラン・未反映] " if ctx.dry_run else ""
        ctx.notifier.send(f"{prefix}Amazonの在庫数を{len(lines)}件変更しました", lines,
                          level="warning" if any(d.quantity == 0 for d in res.changed) else "info")
    # 同じ注意を毎時繰り返さない（内容が変わったものだけ通知）
    prev = set(json.loads(ctx.repo.kv_get("inventory.alerts") or "[]"))
    new_alerts = [a for a in res.alerts if a not in prev]
    if not ctx.dry_run:
        ctx.repo.kv_set("inventory.alerts", json.dumps(res.alerts, ensure_ascii=False))
    if new_alerts:
        ctx.notifier.send("価格・利益率の確認が必要な商品があります", new_alerts, level="warning")
    if res.errors:
        ctx.notifier.send("在庫同期でエラーがありました", [f"{k}: {v}" for k, v in res.errors.items()], level="error")
    return res
