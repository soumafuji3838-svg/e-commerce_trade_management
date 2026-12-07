"""個人情報の暗号化（Fernet）。鍵は環境変数 PII_ENCRYPTION_KEY。"""
from __future__ import annotations

import json
import os

from cryptography.fernet import Fernet, InvalidToken


class PiiCryptoError(Exception):
    pass


def _fernet() -> Fernet:
    key = os.environ.get("PII_ENCRYPTION_KEY")
    if not key:
        raise PiiCryptoError("PII_ENCRYPTION_KEY が設定されていません（.env を確認）")
    try:
        return Fernet(key.encode())
    except Exception as e:  # noqa: BLE001
        raise PiiCryptoError("PII_ENCRYPTION_KEY の形式が不正です") from e


def encrypt_json(data: dict) -> bytes:
    return _fernet().encrypt(json.dumps(data, ensure_ascii=False).encode())


def decrypt_json(token: bytes) -> dict:
    try:
        return json.loads(_fernet().decrypt(token))
    except InvalidToken as e:
        raise PiiCryptoError("個人情報を復号できません（鍵が違う可能性）") from e
