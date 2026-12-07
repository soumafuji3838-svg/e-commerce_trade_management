from __future__ import annotations

from typing import Protocol


class Notifier(Protocol):
    def send(self, title: str, lines: list[str], *, level: str = "info") -> None:
        """level: info / warning / error。個人情報を渡さないこと。"""
        ...
