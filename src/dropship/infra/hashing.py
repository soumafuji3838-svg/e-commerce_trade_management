"""連続注文の判定用ハッシュ。元の値は保存しない。"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import unicodedata


def _key() -> bytes:
    k = os.environ.get("PII_HASH_KEY") or os.environ.get("PII_ENCRYPTION_KEY")
    if not k:
        raise RuntimeError("PII_ENCRYPTION_KEY が設定されていません")
    return k.encode()


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower()
    return re.sub(r"[\s\-‐ー－・,、.。]", "", s)


def pii_hash(value: str | None) -> str | None:
    if not value:
        return None
    return hmac.new(_key(), normalize(value).encode(), hashlib.sha256).hexdigest()
