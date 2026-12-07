"""ManualAdapter：人が仕入先サイトで発注する（初期のデフォルト）。

発注一覧は services/place_orders.py が outbox に書き出す。ここでは「人の作業待ち」を返すだけ。
"""
from __future__ import annotations

from .base import PlaceResult, PurchaseRequest


class ManualAdapter:
    method = "manual"

    def place(self, req: PurchaseRequest, *, dry_run: bool) -> PlaceResult:
        return PlaceResult("awaiting_manual", message="発注一覧に掲載しました。仕入先サイトで発注してください。")
