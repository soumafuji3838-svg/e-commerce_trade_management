from __future__ import annotations

from ...infra.masking import mask_text

ICONS = {"info": "ℹ️", "warning": "⚠️", "error": "🚨"}


class ConsoleNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, list[str]]] = []

    def send(self, title: str, lines: list[str], *, level: str = "info") -> None:
        lines = [mask_text(x) for x in lines]
        self.sent.append((level, title, lines))
        print(f"{ICONS.get(level, '')} {title}")
        for line in lines:
            print(f"  {line}")
