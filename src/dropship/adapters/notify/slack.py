from __future__ import annotations

import json
import logging
import os
import urllib.request

from ...infra.masking import mask_text
from ...infra.retry import RetryableError, RetryPolicy, call_with_retry

log = logging.getLogger(__name__)
ICONS = {"info": ":information_source:", "warning": ":warning:", "error": ":rotating_light:"}


class SlackNotifier:
    def __init__(self, webhook_url: str | None = None):
        self.url = webhook_url or os.environ.get("SLACK_WEBHOOK_URL", "")
        if not self.url:
            raise ValueError("SLACK_WEBHOOK_URL が設定されていません")

    def send(self, title: str, lines: list[str], *, level: str = "info") -> None:
        text = f"{ICONS.get(level, '')} *{mask_text(title)}*\n" + "\n".join(mask_text(x) for x in lines)
        req = urllib.request.Request(self.url, data=json.dumps({"text": text}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")

        def once() -> None:
            try:
                urllib.request.urlopen(req, timeout=10).read()
            except Exception as e:  # noqa: BLE001
                raise RetryableError(type(e).__name__) from e

        try:
            call_with_retry(once, RetryPolicy(max_retries=3), label="slack")
        except RetryableError:
            log.error("Slack への通知に失敗しました: %s", title)
