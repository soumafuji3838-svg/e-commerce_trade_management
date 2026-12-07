"""CsvAdapter：仕入先指定フォーマットの発注CSVを作り、アップロード／メール添付用に保存する。

CSV には配送先住所が入るため、ファイルの権限は所有者のみ（600）にする。
送信（アップロード・メール）は人が行うので、結果は「人の作業待ち」。
"""
from __future__ import annotations

import csv
import os
from pathlib import Path
from typing import Callable

from .base import PlaceResult, PurchaseRequest

# 列名 → 値の取り出し方。仕入先ごとに columns を差し替える。
DEFAULT_COLUMNS: list[tuple[str, str]] = [
    ("注文番号", "order_id"), ("商品コード", "code"), ("数量", "qty"),
    ("お届け先氏名", "name"), ("郵便番号", "postal_code"), ("都道府県", "state"), ("住所", "address"),
    ("電話番号", "phone"), ("送り主名", "ship_from_name"), ("備考", "instructions"),
]


class CsvAdapter:
    method = "csv"

    def __init__(self, out_dir: Path, address_loader: Callable[[str], dict | None],
                 columns: list[tuple[str, str]] | None = None, encoding: str = "cp932"):
        self.out_dir = Path(out_dir)
        self.address_loader = address_loader
        self.columns = columns or DEFAULT_COLUMNS
        self.encoding = encoding  # 国内の仕入先は Shift_JIS 指定が多い

    def place(self, req: PurchaseRequest, *, dry_run: bool) -> PlaceResult:
        addr = self.address_loader(req.amazon_order_id)
        if addr is None:
            return PlaceResult("failed", message="住所がないためCSVを作れません（住所なしモード）")
        self.out_dir.mkdir(parents=True, exist_ok=True)
        prefix = "DRYRUN_" if dry_run else ""
        path = self.out_dir / f"{prefix}{req.supplier_id}_{req.amazon_order_id}.csv"
        base = {
            "order_id": req.amazon_order_id, "name": addr["name"], "postal_code": addr["postal_code"],
            "state": addr["state"], "address": " ".join(addr["address_lines"]), "phone": addr.get("phone", ""),
            "ship_from_name": req.ship_from_name, "instructions": " ".join(req.instructions),
        }
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding=self.encoding, errors="replace", newline="") as f:
            w = csv.writer(f)
            w.writerow([c for c, _ in self.columns])
            for line in req.lines:
                row = {**base, "code": line.supplier_item_code, "qty": line.quantity}
                w.writerow([row[k] for _, k in self.columns])
        return PlaceResult("awaiting_manual", message="発注CSVを作成しました。仕入先へアップロード／送信してください。",
                           files=[str(path)])
