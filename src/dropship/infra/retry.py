"""レート制限を考慮した指数バックオフのリトライ。"""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from typing import Callable, TypeVar

T = TypeVar("T")
log = logging.getLogger(__name__)


class RetryableError(Exception):
    """リトライしてよいエラー（429・5xx・タイムアウトなど）。"""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass
class RetryPolicy:
    max_retries: int = 5
    base_delay: float = 1.0
    max_delay: float = 60.0
    jitter: float = 0.3


def call_with_retry(fn: Callable[[], T], policy: RetryPolicy, *, sleep: Callable[[float], None] = time.sleep,
                    label: str = "api") -> T:
    attempt = 0
    while True:
        try:
            return fn()
        except RetryableError as e:
            if attempt >= policy.max_retries:
                log.error("%s: リトライ上限に達しました（%d回）: %s", label, attempt, e)
                raise
            delay = e.retry_after if e.retry_after is not None else min(policy.max_delay, policy.base_delay * 2 ** attempt)
            delay *= 1 + random.uniform(0, policy.jitter)
            log.warning("%s: %s → %.1f秒後に再試行（%d/%d）", label, e, delay, attempt + 1, policy.max_retries)
            sleep(delay)
            attempt += 1


class RateLimiter:
    """トークンバケット。rate 回/秒、burst 回まで連続可。"""

    def __init__(self, rate: float, burst: int, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rate, self.burst = rate, burst
        self.tokens = float(burst)
        self.clock, self.sleep = clock, sleep
        self.last = clock()

    def acquire(self) -> None:
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
        self.last = now
        if self.tokens < 1:
            wait = (1 - self.tokens) / self.rate
            self.sleep(wait)
            self.last = self.clock()
            self.tokens = 0
        else:
            self.tokens -= 1
