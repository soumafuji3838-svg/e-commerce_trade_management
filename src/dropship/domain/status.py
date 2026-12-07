"""注文の内部ステータスと、許可される遷移（設計書 5章）。"""
from __future__ import annotations

from enum import StrEnum


class Status(StrEnum):
    FETCHED = "FETCHED"
    WAITING_PAYMENT = "WAITING_PAYMENT"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    CHECKED_OK = "CHECKED_OK"
    AWAITING_MANUAL_ORDER = "AWAITING_MANUAL_ORDER"
    ORDERED = "ORDERED"
    SHIPPED = "SHIPPED"
    SHIP_CONFIRMED = "SHIP_CONFIRMED"
    COMPLETED = "COMPLETED"
    CANCEL_AFTER_ORDER = "CANCEL_AFTER_ORDER"
    CANCELLED = "CANCELLED"


LABELS = {
    Status.FETCHED: "取得済",
    Status.WAITING_PAYMENT: "支払待ち",
    Status.NEEDS_REVIEW: "要確認",
    Status.CHECKED_OK: "チェック済",
    Status.AWAITING_MANUAL_ORDER: "発注待ち（手動）",
    Status.ORDERED: "発注済",
    Status.SHIPPED: "出荷済",
    Status.SHIP_CONFIRMED: "通知済",
    Status.COMPLETED: "完了",
    Status.CANCEL_AFTER_ORDER: "発注後キャンセル",
    Status.CANCELLED: "キャンセル",
}

S = Status
ALLOWED: dict[Status, frozenset[Status]] = {
    S.FETCHED: frozenset({S.WAITING_PAYMENT, S.NEEDS_REVIEW, S.CHECKED_OK, S.CANCELLED}),
    S.WAITING_PAYMENT: frozenset({S.FETCHED, S.CANCELLED}),
    S.NEEDS_REVIEW: frozenset({S.CHECKED_OK, S.CANCELLED, S.FETCHED}),  # FETCHED: 再チェック
    S.CHECKED_OK: frozenset({S.AWAITING_MANUAL_ORDER, S.ORDERED, S.NEEDS_REVIEW, S.CANCELLED}),
    S.AWAITING_MANUAL_ORDER: frozenset({S.ORDERED, S.NEEDS_REVIEW, S.CANCELLED}),
    S.ORDERED: frozenset({S.SHIPPED, S.NEEDS_REVIEW, S.CANCEL_AFTER_ORDER}),
    S.SHIPPED: frozenset({S.SHIP_CONFIRMED, S.NEEDS_REVIEW}),
    S.SHIP_CONFIRMED: frozenset({S.COMPLETED}),
    S.CANCEL_AFTER_ORDER: frozenset({S.CANCELLED}),
    S.COMPLETED: frozenset(),
    S.CANCELLED: frozenset(),
}

# 発注済み以降（仕入先が動いている可能性がある）の状態
AFTER_ORDER = frozenset({S.ORDERED, S.SHIPPED, S.SHIP_CONFIRMED, S.COMPLETED})


class InvalidTransition(Exception):
    pass


def can_transition(src: Status, dst: Status) -> bool:
    return dst in ALLOWED[src]


def assert_transition(src: Status, dst: Status) -> None:
    if not can_transition(src, dst):
        raise InvalidTransition(f"{LABELS[src]}（{src}）から {LABELS[dst]}（{dst}）へは変更できません")


def status_on_amazon_cancel(current: Status) -> Status | None:
    """Amazon 側でキャンセルされたときの遷移先。None は変更不要。"""
    if current in (S.CANCELLED, S.CANCEL_AFTER_ORDER):
        return None
    if current == S.ORDERED:
        return S.CANCEL_AFTER_ORDER
    if current in (S.SHIPPED, S.SHIP_CONFIRMED, S.COMPLETED):
        return None  # 出荷後のキャンセルは返品扱い（範囲外。監査ログにのみ記録）
    return S.CANCELLED
