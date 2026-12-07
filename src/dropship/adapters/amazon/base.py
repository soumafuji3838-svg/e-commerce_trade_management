"""Amazon とのやり取りのインターフェース。本物（SP-API）とモックが実装する。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from ...domain.models import Order


@dataclass(frozen=True)
class ShipmentConfirmation:
    amazon_order_id: str
    carrier_code: str
    carrier_name: str
    tracking_number: str
    ship_date: date
    order_item_ids: tuple[str, ...]


class AmazonClient(Protocol):
    def search_orders(self, updated_after: datetime) -> list[Order]:
        """updated_after 以降に更新された出品者出荷（FBM）注文を返す。"""
        ...

    def confirm_shipment(self, c: ShipmentConfirmation) -> None:
        """出荷通知。失敗時は例外（リトライ可能なものは RetryableError）。"""
        ...

    def set_listing_quantity(self, sku: str, quantity: int) -> None:
        ...
