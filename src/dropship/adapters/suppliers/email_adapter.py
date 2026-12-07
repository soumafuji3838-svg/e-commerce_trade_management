"""EmailAdapter：定型の発注メールを送る。仕入先がメール発注を受け付ける場合に使う。

送信先・本文テンプレートは仕入先確定後に設定する。ドライランでは送信しない。
"""
from __future__ import annotations

from .base import PlaceResult, PurchaseRequest


class EmailAdapter:
    method = "email"

    def place(self, req: PurchaseRequest, *, dry_run: bool) -> PlaceResult:
        raise NotImplementedError("メール発注に対応した仕入先が決まった時点で実装します")
