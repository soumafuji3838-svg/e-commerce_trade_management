"""⑤ 追跡番号の取り込み と ⑥ Amazonへの出荷通知。"""
from __future__ import annotations

import csv
import logging
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from ..adapters.amazon.base import ShipmentConfirmation
from ..domain.status import Status
from ..infra.retry import RetryableError
from .context import Context

log = logging.getLogger(__name__)
MAX_CONFIRM_ATTEMPTS = 3
UNVERIFIED_CODE = "TODO_VERIFY"


@dataclass
class ImportResult:
    imported: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def resolve_carrier(ctx: Context, value: str) -> str | None:
    v = value.strip()
    for cid, c in ctx.settings.carriers.items():
        if v.lower() == cid or v == c.name or v.replace(" ", "") == c.name:
            return cid
    return None


def add_tracking(ctx: Context, order_id: str, carrier: str, tracking: str, shipped_on: date | None = None,
                 *, actor: str | None = None) -> str:
    """1件登録。戻り値: imported / duplicate。問題があれば ValueError（理由つき）。"""
    row = ctx.repo.get_order(order_id)
    if row is None:
        raise ValueError(f"{order_id}: 注文が見つかりません")
    cid = resolve_carrier(ctx, carrier)
    if cid is None:
        raise ValueError(f"{order_id}: 配送業者「{carrier}」が carriers.yaml にありません")
    tracking = re.sub(r"[\s-]", "", tracking)
    pattern = ctx.settings.carriers[cid].tracking_pattern
    if not re.fullmatch(pattern, tracking):
        raise ValueError(f"{order_id}: 追跡番号の形式が{ctx.settings.carriers[cid].name}のものではありません")
    st = Status(row["status"])
    if st == Status.AWAITING_MANUAL_ORDER:
        raise ValueError(f"{order_id}: 発注完了が記録されていません。先に dropship po mark-placed を実行してください")
    if st not in (Status.ORDERED, Status.SHIPPED, Status.SHIP_CONFIRMED):
        raise ValueError(f"{order_id}: 現在のステータス（{st}）では追跡番号を登録できません")
    pos = [p for p in ctx.repo.get_purchase_orders(order_id) if p["status"] == "placed"]
    if not pos:
        raise ValueError(f"{order_id}: 発注済みのデータがありません")
    if st != Status.ORDERED:
        existing = {s["tracking_number"] for s in ctx.repo.get_shipments(order_id)}
        if tracking in existing:
            return "duplicate"
        raise ValueError(f"{order_id}: すでに別の追跡番号で出荷済みです（分割出荷は手動対応）")
    shipped = datetime.combine(shipped_on or ctx.now_local().date(), datetime.min.time(), tzinfo=ctx.tz)
    if not ctx.repo.add_shipment(purchase_order_id=pos[-1]["id"], order_id=order_id, carrier_id=cid,
                                 tracking_number=tracking, shipped_at=shipped):
        return "duplicate"
    ctx.repo.set_status(order_id, Status.SHIPPED, reason="追跡番号を登録", detail={"carrier": cid}, actor=actor)
    return "imported"


def import_tracking_csv(ctx: Context, path: Path) -> ImportResult:
    """CSV（列: 注文ID, 配送業者, 追跡番号, 出荷日）を取り込む。処理済みファイルは processed/ へ移す。"""
    res = ImportResult()
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f), start=2):
            oid = (row.get("注文ID") or "").strip()
            if not oid:
                continue
            try:
                shipped = (row.get("出荷日") or "").strip()
                d = date.fromisoformat(shipped.replace("/", "-")) if shipped else None
                outcome = add_tracking(ctx, oid, row.get("配送業者") or "", row.get("追跡番号") or "", d)
                (res.imported if outcome == "imported" else res.duplicates).append(oid)
            except ValueError as e:
                res.errors.append(f"{i}行目 {e}")
            except Exception as e:  # noqa: BLE001
                log.exception("追跡番号の取り込みに失敗")
                res.errors.append(f"{i}行目 {oid}: {type(e).__name__}")
    done = Path(path).parent / "processed"
    done.mkdir(exist_ok=True)
    shutil.move(str(path), done / f"{ctx.now_local():%Y%m%d%H%M%S}_{Path(path).name}")
    if res.errors:
        ctx.notifier.send(f"追跡番号の取り込みでエラーが{len(res.errors)}件あります", res.errors, level="warning")
    return res


def import_tracking_inbox(ctx: Context) -> ImportResult:
    total = ImportResult()
    for p in sorted(ctx.settings.paths["inbox"].glob("tracking*.csv")):
        r = import_tracking_csv(ctx, p)
        total.imported += r.imported
        total.duplicates += r.duplicates
        total.errors += r.errors
    return total


@dataclass
class ConfirmResult:
    confirmed: list[str] = field(default_factory=list)
    dry_run: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)


def confirm_shipments(ctx: Context) -> ConfirmResult:
    res = ConfirmResult()
    for sh in ctx.repo.shipments_to_confirm():
        oid = sh["amazon_order_id"]
        carrier = ctx.settings.carriers[sh["carrier_id"]]
        try:
            if sh["confirm_state"] == "sending":
                # 前回の送信中に止まった。Amazon側で反映済みかもしれないので再送せず人が確認
                ctx.repo.update_shipment(sh["id"], state="failed", error="送信結果が不明")
                ctx.repo.set_status(oid, Status.NEEDS_REVIEW,
                                    reason="出荷通知の結果が不明（セラーセントラルで出荷済みか確認してください）")
                res.failed[oid] = "送信結果が不明"
                continue
            if sh["confirm_attempts"] >= MAX_CONFIRM_ATTEMPTS:
                continue
            conf = ShipmentConfirmation(
                amazon_order_id=oid, carrier_code=carrier.amazon_code, carrier_name=carrier.name,
                tracking_number=sh["tracking_number"],
                ship_date=datetime.fromisoformat(sh["shipped_at"]).date(),
                order_item_ids=tuple(i["order_item_id"] for i in ctx.repo.get_items(oid)),
            )
            if ctx.dry_run:
                ctx.repo.audit("order", oid, "ship_confirm_skipped_dry_run",
                               {"carrier": carrier.id, "tracking_last4": conf.tracking_number[-4:]})
                res.dry_run.append(oid)
                continue
            if carrier.amazon_code == UNVERIFIED_CODE:
                raise ValueError(f"{carrier.name}の CarrierCode が未設定です（carriers.yaml の amazon_code）")
            ctx.repo.update_shipment(sh["id"], state="sending")
            ctx.amazon.confirm_shipment(conf)
            ctx.repo.update_shipment(sh["id"], state="confirmed", count_attempt=True)
            ctx.repo.set_status(oid, Status.SHIP_CONFIRMED, reason="Amazonへ出荷通知")
            res.confirmed.append(oid)
        except Exception as e:  # noqa: BLE001
            kind = "一時的なエラー" if isinstance(e, RetryableError) else type(e).__name__
            msg = f"{kind}: {e}"
            log.warning("出荷通知に失敗 %s: %s", oid, msg)
            ctx.repo.update_shipment(sh["id"], state="failed", error=msg, count_attempt=True)
            res.failed[oid] = msg
            if sh["confirm_attempts"] + 1 >= MAX_CONFIRM_ATTEMPTS or not isinstance(e, RetryableError):
                try:
                    ctx.repo.set_status(oid, Status.NEEDS_REVIEW, reason=f"出荷通知に失敗: {msg}")
                except Exception:  # noqa: BLE001
                    log.exception("要確認への変更に失敗 %s", oid)
    if res.failed:
        ctx.notifier.send(f"Amazonへの出荷通知に失敗した注文が{len(res.failed)}件あります",
                          [f"• {k}: {v}" for k, v in res.failed.items()], level="error")
    return res
