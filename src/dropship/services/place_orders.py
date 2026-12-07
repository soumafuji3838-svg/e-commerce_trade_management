"""④ 仕入先への発注。CHECKED_OK の注文を発注し、手動の発注一覧を書き出す。"""
from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..adapters.suppliers.base import NO_INSERTS_INSTRUCTION, OrderLine, PurchaseRequest, SupplierAdapter
from ..domain.deadline import BusinessCalendar, supplier_ship_date
from ..domain.models import Sku
from ..domain.region import REGION_LABELS, excluded_label
from ..domain.status import Status
from ..infra.crypto import decrypt_json
from .context import Context

log = logging.getLogger(__name__)


@dataclass
class PlaceOrdersResult:
    placed: list[str] = field(default_factory=list)
    awaiting_manual: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    manual_list: Path | None = None


def order_lines(sku: Sku, quantity: int) -> tuple[OrderLine, ...]:
    """supplier_item_code は「品番」または「品番A:1|品番B:2」（1セットあたりの内訳）。"""
    code = sku.supplier_item_code
    if ":" in code:
        lines = []
        for part in code.split("|"):
            c, n = part.split(":")
            lines.append(OrderLine(c.strip(), int(n) * quantity))
        return tuple(lines)
    return (OrderLine(code, sku.units_per_set * quantity),)


def load_address(ctx: Context, order_id: str) -> dict | None:
    enc = ctx.repo.get_pii(order_id)
    return decrypt_json(enc) if enc else None


def build_request(ctx: Context, row) -> PurchaseRequest:
    oid = row["amazon_order_id"]
    items = ctx.repo.get_items(oid)
    sku = ctx.skus[items[0]["sku"]]
    sup = ctx.settings.suppliers[sku.supplier_id]
    planned = supplier_ship_date(ctx.now_local(), sup.cutoff_time, sup.lead_days, BusinessCalendar(sup.holidays))
    ship_from = ctx.settings.business["ship_from_name"]
    instructions = (
        f"送り主（ご依頼主）は「{ship_from}」でお願いします。",
        NO_INSERTS_INSTRUCTION,
    )
    return PurchaseRequest(
        amazon_order_id=oid, supplier_id=sup.id, sku=sku.sku, lines=order_lines(sku, items[0]["quantity"]),
        ship_from_name=ship_from, instructions=instructions,
        ship_by=(datetime.fromisoformat(row["ship_by"]).astimezone(ctx.tz).strftime("%Y-%m-%d %H:%M")
                 if row["ship_by"] else ""),
        planned_ship_date=planned.isoformat(), region_label=REGION_LABELS.get(row["region"], row["region"]),
        needs_manual_address=row["pii_status"] != "stored",
    )


def place_orders(ctx: Context, adapters: dict[str, SupplierAdapter]) -> PlaceOrdersResult:
    res = PlaceOrdersResult()
    for row in ctx.repo.orders_in(Status.CHECKED_OK):
        oid = row["amazon_order_id"]
        try:
            req = build_request(ctx, row)
            sup = ctx.settings.suppliers[req.supplier_id]
            adapter = adapters[sup.order_method]
            po, created = ctx.repo.create_purchase_order(order_id=oid, supplier_id=req.supplier_id,
                                                         method=adapter.method, payload=req.to_payload(),
                                                         ship_from_name=req.ship_from_name)
            if not created and po["status"] in ("prepared", "placed"):
                # すでに発注データがある（前回途中で止まった等）。二重に発注しない
                log.warning("注文 %s は発注データ作成済み（po=%s, %s）", oid, po["id"], po["status"])
                if po["status"] == "placed":
                    ctx.repo.set_status(oid, Status.ORDERED, reason="発注済みの発注データを検出")
                    continue
                if adapter.method != "manual":
                    ctx.repo.set_status(oid, Status.NEEDS_REVIEW, reason="発注データが作成済みで結果が不明（二重発注防止）",
                                        detail={"po_id": po["id"]})
                    res.failed[oid] = "発注結果が不明のため要確認（仕入先側で発注済みか確認してください）"
                    continue
            result = adapter.place(req, dry_run=ctx.dry_run)
            if result.outcome == "placed":
                ctx.repo.update_purchase_order(po["id"], status="placed", supplier_ref=result.supplier_ref,
                                               placed_by="system")
                ctx.repo.set_status(oid, Status.ORDERED, reason="仕入先へ発注", detail={"po_id": po["id"]})
                res.placed.append(oid)
            elif result.outcome == "awaiting_manual":
                ctx.repo.set_status(oid, Status.AWAITING_MANUAL_ORDER, reason=result.message,
                                    detail={"po_id": po["id"], "files": result.files})
                res.awaiting_manual.append(oid)
            else:
                ctx.repo.update_purchase_order(po["id"], status="failed", error=result.message)
                ctx.repo.set_status(oid, Status.NEEDS_REVIEW, reason=f"発注失敗: {result.message}")
                res.failed[oid] = result.message
        except Exception as e:  # noqa: BLE001
            log.exception("注文 %s の発注に失敗", oid)
            msg = f"{type(e).__name__}: {e}"
            res.failed[oid] = msg
            try:
                ctx.repo.set_status(oid, Status.NEEDS_REVIEW, reason=f"発注処理でエラー: {type(e).__name__}")
            except Exception:  # noqa: BLE001
                log.exception("要確認への変更にも失敗: %s", oid)

    res.manual_list = write_manual_list(ctx)
    if res.failed:
        ctx.notifier.send(f"発注できなかった注文が{len(res.failed)}件あります（要確認）",
                          [f"• {k}: {v}" for k, v in res.failed.items()], level="error")
    if res.awaiting_manual:
        ctx.notifier.send(f"仕入先サイトでの発注が{len(res.awaiting_manual)}件増えました",
                          [f"• {x}" for x in res.awaiting_manual] +
                          [f"発注一覧: {res.manual_list}", "発注したら: dropship po mark-placed <注文ID> --ref <仕入先の注文番号> --by <名前>"])
    return res


MANUAL_COLUMNS = ["注文ID", "出荷期限", "出荷予定日", "仕入先", "SKU", "仕入先品番と数量", "配送先地域",
                  "送り主名", "同梱物の指示", "住所の確認方法"]


def write_manual_list(ctx: Context) -> Path:
    """発注待ち（手動）の全注文を一覧にする。個人情報は書かない。"""
    out = ctx.settings.paths["outbox"]
    out.mkdir(parents=True, exist_ok=True)
    prefix = "DRYRUN_" if ctx.dry_run else ""
    path = out / f"{prefix}manual_orders.csv"
    rows = []
    ex = excluded_label(ctx.settings.excluded_regions)
    manual_addr_note = "セラーセントラルの注文詳細で確認" + (f"（{ex}なら発注しない）" if ex else "")
    for row in ctx.repo.orders_in(Status.AWAITING_MANUAL_ORDER):
        pos = [p for p in ctx.repo.get_purchase_orders(row["amazon_order_id"]) if p["status"] == "prepared"]
        if not pos:
            continue
        p = json.loads(pos[-1]["payload_json"])
        sup = ctx.settings.suppliers.get(p["supplier_id"])
        rows.append([
            p["amazon_order_id"], p["ship_by"], p["planned_ship_date"], sup.name if sup else p["supplier_id"],
            p["sku"], " / ".join(f"{x['code']} × {x['qty']}" for x in p["lines"]), p["region"],
            p["ship_from_name"], " ".join(p["instructions"]),
            manual_addr_note if p["needs_manual_address"]
            else f"dropship po address {p['amazon_order_id']}",
        ])
    # Excel で文字化けしないよう BOM 付き UTF-8
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(MANUAL_COLUMNS)
        w.writerows(rows)
    return path


def mark_placed(ctx: Context, order_id: str, *, supplier_ref: str, by: str) -> None:
    """人が仕入先サイトで発注したことを記録する。"""
    row = ctx.repo.get_order(order_id)
    if row is None:
        raise KeyError(f"注文 {order_id} がありません")
    if row["status"] != Status.AWAITING_MANUAL_ORDER:
        raise ValueError(f"注文 {order_id} は「発注待ち（手動）」ではありません（現在: {row['status']}）")
    pos = [p for p in ctx.repo.get_purchase_orders(order_id) if p["status"] == "prepared"]
    if not pos:
        raise ValueError(f"注文 {order_id} に発注待ちのデータがありません")
    ctx.repo.update_purchase_order(pos[-1]["id"], status="placed", supplier_ref=supplier_ref, placed_by=by)
    ctx.repo.set_status(order_id, Status.ORDERED, reason="手動で発注完了", detail={"supplier_ref": supplier_ref},
                        actor=by)
