"""ログ・通知に個人情報を出さないためのマスク処理。"""
from __future__ import annotations

import re

_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "***@***"),          # メールアドレス
    (re.compile(r"\b0\d{1,4}-?\d{1,4}-?\d{3,4}\b"), "***-****"),     # 電話番号
    (re.compile(r"〒?\s?\d{3}-?\d{4}"), "〒***-****"),                 # 郵便番号
]


def mask_text(text: str) -> str:
    for pat, repl in _PATTERNS:
        text = pat.sub(repl, text)
    return text


def mask_name(name: str) -> str:
    if not name:
        return ""
    return name[0] + "*" * (len(name) - 1)
