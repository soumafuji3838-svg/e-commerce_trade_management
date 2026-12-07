"""1回の実行で共有するもの（設定・DB・外部クライアント）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from ..adapters.amazon.base import AmazonClient
from ..adapters.notify.base import Notifier
from ..config import Settings
from ..domain.models import Sku
from ..repository.sqlite import Repository


@dataclass
class Context:
    settings: Settings
    repo: Repository
    amazon: AmazonClient
    notifier: Notifier
    skus: dict[str, Sku] = field(default_factory=dict)
    clock: callable = lambda: datetime.now(timezone.utc)

    @property
    def dry_run(self) -> bool:
        return self.repo.dry_run

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.settings.timezone)

    def now(self) -> datetime:
        return self.clock()

    def now_local(self) -> datetime:
        return self.clock().astimezone(self.tz)
