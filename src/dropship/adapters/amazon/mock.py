"""テスト・ドライラン用のモック。JSON ファイルの注文を返し、書き込みは記録するだけ。"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from ...domain.models import Order, OrderItem, ShippingAddress
from .base import ShipmentConfirmation


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def order_from_dict(d: dict) -> Order:
    addr = d.get("address")
    return Order(
        amazon_order_id=d["amazon_order_id"],
        amazon_status=d["amazon_status"],
        fulfillment_channel=d.get("fulfillment_channel", "MFN"),
        purchased_at=_dt(d["purchased_at"]),
        last_updated_at=_dt(d.get("last_updated_at") or d["purchased_at"]),
        ship_by=_dt(d.get("ship_by")),
        deliver_by=_dt(d.get("deliver_by")),
        order_total=int(d["order_total"]),
        shipping_charged=int(d.get("shipping_charged", 0)),
        items=tuple(OrderItem(i["order_item_id"], i["sku"], i.get("asin", ""), int(i["quantity"]),
                              int(i["item_price"]), int(i.get("item_tax", 0))) for i in d["items"]),
        address=ShippingAddress(addr["name"], addr["postal_code"], addr["state"], tuple(addr["address_lines"]),
                                addr.get("phone", "")) if addr else None,
        buyer_key=d.get("buyer_key"),
        is_gift=bool(d.get("is_gift", False)),
        has_delivery_preference=bool(d.get("has_delivery_preference", False)),
    )


class MockAmazonClient:
    def __init__(self, orders: list[Order] | None = None, fail_times: int = 0):
        self.orders = list(orders or [])
        self.confirmations: list[ShipmentConfirmation] = []
        self.quantities: dict[str, int] = {}
        self.fail_times = fail_times  # confirm_shipment を最初の N 回失敗させる（テスト用）

    @classmethod
    def from_json(cls, path: Path) -> "MockAmazonClient":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls([order_from_dict(d) for d in data])

    def search_orders(self, updated_after: datetime) -> list[Order]:
        return [o for o in self.orders if o.last_updated_at >= updated_after]

    def confirm_shipment(self, c: ShipmentConfirmation) -> None:
        from ...infra.retry import RetryableError

        if self.fail_times > 0:
            self.fail_times -= 1
            raise RetryableError("mock 503")
        self.confirmations.append(c)

    def set_listing_quantity(self, sku: str, quantity: int) -> None:
        self.quantities[sku] = quantity
