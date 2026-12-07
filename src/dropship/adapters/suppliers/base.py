"""仕入先への発注アダプターのインターフェース。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

NO_INSERTS_INSTRUCTION = "仕入先様の納品書・請求書・価格表・チラシ等の販促物は同梱しないでください。"


@dataclass(frozen=True)
class OrderLine:
    supplier_item_code: str
    quantity: int


@dataclass(frozen=True)
class PurchaseRequest:
    """発注内容。個人情報は含めない（住所はアダプター内で必要なときだけ復号する）。"""

    amazon_order_id: str
    supplier_id: str
    sku: str
    lines: tuple[OrderLine, ...]
    ship_from_name: str
    instructions: tuple[str, ...]
    ship_by: str
    planned_ship_date: str
    region_label: str
    needs_manual_address: bool  # 住所なしモード

    def to_payload(self) -> dict:
        return {
            "amazon_order_id": self.amazon_order_id, "supplier_id": self.supplier_id, "sku": self.sku,
            "lines": [{"code": x.supplier_item_code, "qty": x.quantity} for x in self.lines],
            "ship_from_name": self.ship_from_name, "instructions": list(self.instructions),
            "ship_by": self.ship_by, "planned_ship_date": self.planned_ship_date,
            "region": self.region_label, "needs_manual_address": self.needs_manual_address,
        }


@dataclass
class PlaceResult:
    outcome: str  # placed（発注完了）/ awaiting_manual（人の作業待ち）/ failed
    supplier_ref: str | None = None
    message: str = ""
    files: list[str] = field(default_factory=list)


class SupplierAdapter(Protocol):
    method: str

    def place(self, req: PurchaseRequest, *, dry_run: bool) -> PlaceResult:
        ...
