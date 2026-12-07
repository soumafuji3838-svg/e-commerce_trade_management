"""個人情報の削除、注文の完了処理、DBバックアップ、死活監視。"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from ..domain.status import Status
from .context import Context


@dataclass
class RetentionResult:
    scheduled: list[str] = field(default_factory=list)
    purged: list[str] = field(default_factory=list)
    completed: list[str] = field(default_factory=list)


def apply_pii_retention(ctx: Context) -> RetentionResult:
    """配達完了（不明なら出荷日＋想定配達日数）から N 日で個人情報を削除する。"""
    s = ctx.settings
    res = RetentionResult()
    now = ctx.now()
    keep = timedelta(days=s.pii_retention_days)
    for row in ctx.repo.orders_in(Status.SHIP_CONFIRMED):
        oid = row["amazon_order_id"]
        if row["delivered_at"]:
            base = datetime.fromisoformat(row["delivered_at"])
        else:
            shipped = [datetime.fromisoformat(x["shipped_at"]) for x in ctx.repo.get_shipments(oid)]
            if not shipped:
                continue
            base = max(shipped) + timedelta(days=s.pii_fallback_delivery_days)
        purge_after = base + keep
        if ctx.repo.get_pii(oid) is not None:
            ctx.repo.set_pii_purge_after(oid, purge_after)
            res.scheduled.append(oid)
        elif now >= purge_after:
            ctx.repo.set_status(oid, Status.COMPLETED, reason="配達完了・保存期間終了")
            res.completed.append(oid)
    # キャンセルされた注文の個人情報は不要なので削除対象にする
    for row in ctx.repo.orders_in(Status.CANCELLED):
        if ctx.repo.get_pii(row["amazon_order_id"]) is not None:
            ctx.repo.set_pii_purge_after(row["amazon_order_id"], now)
    res.purged = ctx.repo.purge_expired_pii(now)
    return res


def backup_db(ctx: Context, keep: int = 7) -> Path:
    src = Path(ctx.repo.path)
    dest_dir = src.parent / "backups"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{src.stem}-{ctx.now_local():%Y%m%d}.sqlite3"
    with sqlite3.connect(dest) as out:
        ctx.repo.conn.backup(out)
    dest.chmod(0o600)
    for old in sorted(dest_dir.glob(f"{src.stem}-*.sqlite3"))[:-keep]:
        old.unlink()
    return dest


def record_heartbeat(ctx: Context, job: str) -> None:
    ctx.repo.kv_set(f"heartbeat.{job}", ctx.now().isoformat())


def check_health(ctx: Context, limits_minutes: dict[str, int]) -> list[str]:
    """ジョブの最終正常終了が古すぎれば理由を返し、通知する。"""
    problems = []
    now = ctx.now()
    for job, limit in limits_minutes.items():
        v = ctx.repo.kv_get(f"heartbeat.{job}")
        if v is None:
            problems.append(f"{job}: 一度も正常終了していません")
        elif now - datetime.fromisoformat(v) > timedelta(minutes=limit):
            problems.append(f"{job}: 最後の正常終了が {datetime.fromisoformat(v).astimezone(ctx.tz):%m/%d %H:%M} です")
    if problems:
        ctx.notifier.send("定期処理が止まっている可能性があります", problems, level="error")
    return problems
