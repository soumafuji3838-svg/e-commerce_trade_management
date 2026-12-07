"""③ 発注前チェック。1チェック＝1関数。1つでもNGなら自動発注しない。

各関数は外部に依存せず、CheckInput だけを見て判定する。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Callable

from ..config import Settings, SupplierConfig
from .deadline import BusinessCalendar, meets_ship_by, supplier_ship_date
from .models import Sku
from .profit import order_profit
from .region import HONSHU, REGION_LABELS, UNKNOWN


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    reason: str
    values: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ItemView:
    sku: str
    quantity: int
    item_price: int


@dataclass(frozen=True)
class Snapshot:
    observed_at: datetime
    sale_status: str  # on_sale / check / discontinued
    quantity: int | None


@dataclass(frozen=True)
class CheckInput:
    order_id: str
    now_local: datetime
    ship_by: datetime | None
    order_total: int
    shipping_charged: int
    region: str
    pii_available: bool
    is_gift: bool
    has_delivery_preference: bool
    items: tuple[ItemView, ...]
    skus: dict[str, Sku]
    suppliers: dict[str, SupplierConfig]
    snapshots: dict[str, Snapshot | None]
    recent_same_buyer: int
    recent_same_address: int
    settings: Settings


CHECK_LABELS = {
    "sku_registered": "SKU対応表",
    "scope": "自動処理の範囲",
    "listing_active": "出品状態",
    "stock": "在庫・販売状況",
    "profit": "利益率",
    "deadline": "出荷期限",
    "order_amount": "高額注文",
    "repeat_orders": "連続注文",
    "region": "配送地域",
    "special_request": "特殊な注文",
}


def _ok(name: str, reason: str = "OK", **values: Any) -> CheckResult:
    return CheckResult(name, True, reason, values)


def _ng(name: str, reason: str, **values: Any) -> CheckResult:
    return CheckResult(name, False, reason, values)


def _sku_of(ci: CheckInput) -> Sku | None:
    return ci.skus.get(ci.items[0].sku) if ci.items else None


def check_sku_registered(ci: CheckInput) -> CheckResult:
    missing = [i.sku for i in ci.items if i.sku not in ci.skus]
    if not ci.items:
        return _ng("sku_registered", "注文明細がありません")
    if missing:
        return _ng("sku_registered", f"対応表にないSKU: {', '.join(missing)}", missing=missing)
    return _ok("sku_registered")


def check_scope(ci: CheckInput) -> CheckResult:
    if ci.settings.auto_scope != "single_item_single_supplier":
        return _ok("scope", "範囲制限なし")
    suppliers = {ci.skus[i.sku].supplier_id for i in ci.items if i.sku in ci.skus}
    if len(ci.items) != 1:
        return _ng("scope", f"複数SKUの注文です（{len(ci.items)}種類）", lines=len(ci.items))
    if ci.items[0].quantity != 1:
        return _ng("scope", f"数量が{ci.items[0].quantity}個です（自動処理は1個のみ）", quantity=ci.items[0].quantity)
    if len(suppliers) > 1:
        return _ng("scope", "複数の仕入先にまたがる注文です")
    return _ok("scope")


def check_listing_active(ci: CheckInput) -> CheckResult:
    sku = _sku_of(ci)
    if sku is None:
        return _ng("listing_active", "SKU不明")
    if not sku.active:
        return _ng("listing_active", "対応表で出品停止（active=no）になっているSKUです")
    if sku.listing.get("supplier_status") == "販売終了":
        return _ng("listing_active", "対応表で仕入先が「販売終了」になっています")
    return _ok("listing_active")


def check_stock(ci: CheckInput) -> CheckResult:
    sku = _sku_of(ci)
    if sku is None:
        return _ng("stock", "SKU不明")
    sup = ci.suppliers.get(sku.supplier_id)
    if sup is None:
        return _ng("stock", f"仕入先 {sku.supplier_id} の設定がありません")
    snap = ci.snapshots.get(sku.sku)
    if snap is None:
        return _ng("stock", "仕入先の在庫・販売状況が一度も記録されていません")
    age = ci.now_local - snap.observed_at
    max_age = timedelta(hours=sup.stock_max_age_hours)
    vals = {"observed_at": snap.observed_at.isoformat(), "max_age_hours": sup.stock_max_age_hours,
            "age_hours": round(age.total_seconds() / 3600, 1)}
    if age > max_age:
        return _ng("stock", f"在庫・販売状況の確認が古すぎます（{vals['age_hours']}時間前、上限{sup.stock_max_age_hours}時間）", **vals)
    if snap.sale_status != "on_sale":
        label = {"check": "要確認", "discontinued": "販売終了"}.get(snap.sale_status, snap.sale_status)
        return _ng("stock", f"仕入先の販売状況が「{label}」です", **vals)
    if sup.stock_mode == "quantity":
        need = ci.items[0].quantity * sku.units_per_set
        if snap.quantity is None or snap.quantity < need:
            return _ng("stock", f"仕入先在庫が足りません（在庫{snap.quantity}、必要{need}）", need=need,
                       quantity=snap.quantity, **vals)
    return _ok("stock", **vals)


def _shipping_fee(ci: CheckInput, sku: Sku) -> tuple[int, str]:
    sup = ci.suppliers[sku.supplier_id]
    table = ci.settings.fee_tables[sup.fee_table]
    region = ci.region if ci.region in table else HONSHU
    return table[region], region


def check_profit(ci: CheckInput) -> CheckResult:
    sku = _sku_of(ci)
    if sku is None or sku.supplier_id not in ci.suppliers:
        return _ng("profit", "SKUまたは仕入先が不明")
    if sku.wholesale_price_incl_tax is None:
        return _ng("profit", "対応表に卸価格が入っていません")
    item = ci.items[0]
    fee, fee_region = _shipping_fee(ci, sku)
    rate = sku.referral_fee_rate or ci.settings.default_referral_fee_rate
    cost = sku.wholesale_price_incl_tax * sku.units_per_set * item.quantity
    r = order_profit(item_price=item.item_price, shipping_charged=ci.shipping_charged, cost=cost,
                     shipping_fee=fee, referral_fee_rate=rate, return_reserve_rate=ci.settings.return_reserve_rate)
    threshold = ci.settings.margin_threshold(ci.region)
    vals = {**r.as_dict(), "threshold": str(threshold), "fee_region": fee_region, "referral_fee_rate": str(rate)}
    note = "（地域未確認のため本州等の手数料で計算）" if ci.region == UNKNOWN else ""
    pct = (r.margin_rate * 100).quantize(Decimal("0.1"))
    if r.margin_rate < threshold:
        return _ng("profit", f"利益率{pct}%が下限{threshold * 100:.0f}%未満です（利益{r.profit}円）{note}", **vals)
    return _ok("profit", f"利益率{pct}%（利益{r.profit}円）{note}", **vals)


def check_deadline(ci: CheckInput) -> CheckResult:
    if ci.ship_by is None:
        return _ng("deadline", "Amazonの出荷期限が取得できていません")
    sku = _sku_of(ci)
    if sku is None or sku.supplier_id not in ci.suppliers:
        return _ng("deadline", "SKUまたは仕入先が不明")
    sup = ci.suppliers[sku.supplier_id]
    cal = BusinessCalendar(sup.holidays)
    ship_by_local = ci.ship_by.astimezone(ci.now_local.tzinfo)
    planned = supplier_ship_date(ci.now_local, sup.cutoff_time, sup.lead_days, cal)
    vals = {"planned_ship_date": planned.isoformat(), "ship_by": ship_by_local.isoformat()}
    if not meets_ship_by(planned, ship_by_local):
        return _ng("deadline", f"今発注しても出荷予定 {planned} で、期限 {ship_by_local.date()} に間に合いません", **vals)
    return _ok("deadline", f"出荷予定 {planned}（期限 {ship_by_local.date()}）", **vals)


def check_order_amount(ci: CheckInput) -> CheckResult:
    limit = ci.settings.max_order_total_jpy
    if ci.order_total > limit:
        return _ng("order_amount", f"注文金額{ci.order_total}円が上限{limit}円を超えています（高額注文）",
                   order_total=ci.order_total, limit=limit)
    return _ok("order_amount", order_total=ci.order_total, limit=limit)


def check_repeat_orders(ci: CheckInput) -> CheckResult:
    n = ci.settings.repeat_max_orders
    h = ci.settings.repeat_window_hours
    worst = max(ci.recent_same_buyer, ci.recent_same_address) + 1  # この注文を含む件数
    vals = {"same_buyer": ci.recent_same_buyer + 1, "same_address": ci.recent_same_address + 1,
            "window_hours": h, "max": n}
    if worst >= n:
        return _ng("repeat_orders", f"同じ購入者または住所から{h}時間以内に{worst}件の注文があります", **vals)
    return _ok("repeat_orders", **vals)


def check_region(ci: CheckInput) -> CheckResult:
    if ci.region == UNKNOWN:
        if not ci.pii_available:
            return _ok("region", "住所なしモード：発注時にセラーセントラルで配送先地域を確認してください"
                       "（配送対象外の地域なら発注しない）",
                       region=ci.region, needs_manual_region=True)
        return _ng("region", "配送先の地域を判定できません（郵便番号を確認してください）", region=ci.region)
    if ci.region in ci.settings.excluded_regions:
        return _ng("region", f"配送対象外の地域（{REGION_LABELS[ci.region]}）への注文です。発注せず、購入者への連絡と"
                   "キャンセルを検討してください（Amazonの配送設定も確認）", region=ci.region, excluded=True)
    return _ok("region", REGION_LABELS[ci.region], region=ci.region)


def check_special_request(ci: CheckInput) -> CheckResult:
    if ci.is_gift:
        return _ng("special_request", "ギフト注文です（ギフト対応の可否を確認してください）")
    if ci.has_delivery_preference:
        return _ng("special_request", "配送日時などの指定がある注文です")
    return _ok("special_request")


ALL_CHECKS: list[Callable[[CheckInput], CheckResult]] = [
    check_sku_registered, check_scope, check_listing_active, check_stock, check_profit,
    check_deadline, check_order_amount, check_repeat_orders, check_region, check_special_request,
]


def run_checks(ci: CheckInput) -> list[CheckResult]:
    first = check_sku_registered(ci)
    if not first.passed:
        return [first]  # SKUが分からなければ他は判定できない
    results = [first]
    for fn in ALL_CHECKS[1:]:
        try:
            results.append(fn(ci))
        except Exception as e:  # noqa: BLE001  判定できない＝NG
            results.append(_ng(fn.__name__.removeprefix("check_"), f"判定中にエラー: {type(e).__name__}"))
    return results
