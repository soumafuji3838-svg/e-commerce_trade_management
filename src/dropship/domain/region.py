"""配送先の地域判定（直送手数料の区分）。"""
from __future__ import annotations

import re

HONSHU = "honshu"          # 本州・四国・九州（基本料金）
HOKKAIDO = "hokkaido"
OKINAWA = "okinawa"
REMOTE_ISLAND = "remote_island"
UNKNOWN = "unknown"

REGION_LABELS = {
    HONSHU: "本州等",
    HOKKAIDO: "北海道",
    OKINAWA: "沖縄",
    REMOTE_ISLAND: "離島",
    UNKNOWN: "不明",
}


def excluded_label(regions) -> str:
    """配送対象外の地域を「北海道・沖縄・離島」のような表記にする。"""
    order = [HOKKAIDO, OKINAWA, REMOTE_ISLAND]
    return "・".join(REGION_LABELS[r] for r in order if r in regions)


def normalize_postal(postal: str | None) -> str | None:
    if not postal:
        return None
    digits = re.sub(r"\D", "", postal.translate(str.maketrans("０１２３４５６７８９", "0123456789")))
    return digits if len(digits) == 7 else None


def classify_region(postal: str | None, state: str | None, remote_island_prefixes: tuple[str, ...] = ()) -> str:
    """郵便番号（優先）と都道府県から地域を判定する。判定できなければ UNKNOWN。"""
    p = normalize_postal(postal)
    if p:
        if any(p.startswith(pre) for pre in remote_island_prefixes):
            return REMOTE_ISLAND
        if p.startswith("90"):  # 900〜909: 沖縄県
            return OKINAWA
        if p.startswith("0"):   # 001〜099: 北海道
            return HOKKAIDO
        return HONSHU
    if state:
        if "北海道" in state or state.lower().startswith("hokkaido"):
            return HOKKAIDO
        if "沖縄" in state or state.lower().startswith("okinawa"):
            return OKINAWA
    return UNKNOWN
