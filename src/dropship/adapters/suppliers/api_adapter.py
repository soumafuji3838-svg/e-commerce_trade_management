"""ApiAdapter：仕入先が発注APIを提供している場合（インターフェースのみ）。"""
from __future__ import annotations

from .base import PlaceResult, PurchaseRequest


class ApiAdapter:
    method = "api"

    def place(self, req: PurchaseRequest, *, dry_run: bool) -> PlaceResult:
        raise NotImplementedError("API発注に対応した仕入先が決まった時点で実装します")
