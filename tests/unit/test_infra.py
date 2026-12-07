import pytest

from dropship.domain.models import ShippingAddress
from dropship.infra.crypto import decrypt_json, encrypt_json
from dropship.infra.hashing import pii_hash
from dropship.infra.masking import mask_text
from dropship.infra.retry import RetryableError, RetryPolicy, call_with_retry


def test_retry_then_success():
    calls, sleeps = [], []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise RetryableError("429")
        return "ok"

    assert call_with_retry(fn, RetryPolicy(max_retries=5, jitter=0), sleep=sleeps.append) == "ok"
    assert sleeps == [1.0, 2.0]  # 指数バックオフ


def test_retry_gives_up_and_honors_retry_after():
    sleeps = []

    def fn():
        raise RetryableError("429", retry_after=7)

    with pytest.raises(RetryableError):
        call_with_retry(fn, RetryPolicy(max_retries=2, jitter=0), sleep=sleeps.append)
    assert sleeps == [7, 7]


def test_non_retryable_is_raised_immediately():
    sleeps = []

    def fn():
        raise ValueError("400")

    with pytest.raises(ValueError):
        call_with_retry(fn, RetryPolicy(), sleep=sleeps.append)
    assert sleeps == []


def test_crypto_roundtrip():
    tok = encrypt_json({"name": "テスト 太郎"})
    assert "テスト".encode() not in tok
    assert decrypt_json(tok)["name"] == "テスト 太郎"


def test_masking_and_repr():
    assert "03-1234-5678" not in mask_text("tel 03-1234-5678 mail a@b.jp 〒100-0001")
    assert "a@b.jp" not in mask_text("mail a@b.jp")
    assert "100-0001" not in mask_text("〒100-0001")
    a = ShippingAddress("テスト 太郎", "100-0001", "東京都", ("x",))
    assert "テスト" not in repr(a) and "テスト" not in f"{a}"


def test_hash_normalizes():
    assert pii_hash("東京都 千代田区１－１") == pii_hash("東京都千代田区1-1")
    assert pii_hash(None) is None
