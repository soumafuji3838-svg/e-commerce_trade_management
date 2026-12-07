"""業務データの型。外部APIやDBに依存しない。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class Sku:
    sku: str
    asin: str
    supplier_id: str
    supplier_item_code: str
    units_per_set: int
    wholesale_price_incl_tax: int | None  # 1個あたり。未確定なら None
    referral_fee_rate: Decimal | None
    sale_price: int | None
    active: bool
    listing: dict[str, str] = field(default_factory=dict)  # 出品文言用の列


@dataclass(frozen=True)
class OrderItem:
    order_item_id: str
    sku: str
    asin: str
    quantity: int
    item_price: int  # 明細合計（税込）
    item_tax: int = 0


@dataclass(frozen=True)
class ShippingAddress:
    """購入者の個人情報。ログ・通知には絶対に出さない。"""

    name: str
    postal_code: str
    state: str
    address_lines: tuple[str, ...]
    phone: str = ""

    def __repr__(self) -> str:  # 誤ってログに出ても中身が見えないようにする
        return "ShippingAddress(***)"

    __str__ = __repr__


@dataclass(frozen=True)
class Order:
    amazon_order_id: str
    amazon_status: str  # Pending / Unshipped / PartiallyShipped / Shipped / Canceled
    fulfillment_channel: str  # MFN / AFN
    purchased_at: datetime
    last_updated_at: datetime
    ship_by: datetime | None
    deliver_by: datetime | None
    order_total: int
    shipping_charged: int
    items: tuple[OrderItem, ...]
    address: ShippingAddress | None = None  # ロール未承認なら None
    buyer_key: str | None = None            # 購入者を識別する値（ハッシュ化して使う）
    is_gift: bool = False
    has_delivery_preference: bool = False   # 配送日時指定など
