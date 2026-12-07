"""利益計算と必要販売価格の計算。金額は円（int）、率は Decimal。"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal


def _yen(d: Decimal) -> int:
    return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def required_sale_price(
    *,
    wholesale_price_incl_tax: int,
    units: int,
    shipping_fee: int,
    referral_fee_rate: Decimal,
    target_margin_rate: Decimal,
    return_reserve_rate: Decimal = Decimal(0),
    rounding_yen: int = 10,
) -> int:
    """必要販売価格（税込）。運営文書の式:
    (卸価格(税込) × 個数 + 直送手数料) ÷ (1 − 手数料率 − 目標利益率 − 返品引当率)
    を rounding_yen 単位で切り上げる。
    """
    denom = Decimal(1) - referral_fee_rate - target_margin_rate - return_reserve_rate
    if denom <= 0:
        raise ValueError("手数料率と利益率の合計が100%以上です")
    if units < 1:
        raise ValueError("個数は1以上です")
    raw = Decimal(wholesale_price_incl_tax * units + shipping_fee) / denom
    step = Decimal(rounding_yen)
    return int((raw / step).to_integral_value(rounding=ROUND_CEILING) * step)


@dataclass(frozen=True)
class ProfitResult:
    revenue: int          # 販売価格 + 購入者が払った送料
    cost: int             # 原価合計
    shipping_fee: int     # 仕入先の直送手数料
    referral_fee: int     # Amazon販売手数料
    return_reserve: int   # 返品引当
    profit: int
    margin_rate: Decimal  # profit ÷ 販売価格

    def as_dict(self) -> dict:
        d = self.__dict__.copy()
        d["margin_rate"] = str(self.margin_rate.quantize(Decimal("0.0001")))
        return d


def order_profit(
    *,
    item_price: int,
    shipping_charged: int,
    cost: int,
    shipping_fee: int,
    referral_fee_rate: Decimal,
    return_reserve_rate: Decimal = Decimal(0),
) -> ProfitResult:
    """1注文の利益（すべて税込）。
    販売手数料は購入者の支払総額（販売価格＋送料）にかかるものとして計算する。
    利益率の分母は販売価格（設計書 6章③）。
    """
    if item_price <= 0:
        raise ValueError("販売価格が0以下です")
    revenue = item_price + shipping_charged
    referral = _yen(Decimal(revenue) * referral_fee_rate)
    reserve = _yen(Decimal(item_price) * return_reserve_rate)
    profit = revenue - cost - shipping_fee - referral - reserve
    margin = Decimal(profit) / Decimal(item_price)
    return ProfitResult(revenue, cost, shipping_fee, referral, reserve, profit, margin)
