"""SKU対応表（data/sku_master.csv）の読み込みと検証。"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import Sku

REQUIRED_COLUMNS = [
    "sku", "asin", "supplier_id", "supplier_item_code", "units_per_set",
    "wholesale_price_incl_tax", "referral_fee_rate", "sale_price", "active",
]

LISTING_COLUMNS = [
    "brand_series", "product_name", "set_pattern", "set_items", "usage_title", "usage_text", "usage_detail",
    "material", "size", "content", "origin", "color", "how_to_use", "spec_source",
    "image_reuse_allowed", "supplier_status",
]

TRUE_WORDS = {"1", "true", "yes", "y", "はい", "○", "出品中"}


@dataclass
class SkuMasterResult:
    skus: dict[str, Sku]
    errors: list[str]

    @property
    def ok(self) -> bool:
        return not self.errors


def _int_or_none(v: str, col: str, line: int, errors: list[str]) -> int | None:
    v = (v or "").replace(",", "").replace("円", "").strip()
    if v == "":
        return None
    try:
        return int(v)
    except ValueError:
        errors.append(f"{line}行目: {col} が数値ではありません（{v}）")
        return None


def parse_sku_master(path: Path, known_suppliers: set[str]) -> SkuMasterResult:
    errors: list[str] = []
    skus: dict[str, Sku] = {}
    if not path.exists():
        return SkuMasterResult({}, [f"SKU対応表がありません: {path}"])
    # Excel で保存した CSV（BOM 付き UTF-8）にも対応
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            return SkuMasterResult({}, [f"必須の列がありません: {', '.join(missing)}"])
        for i, row in enumerate(reader, start=2):
            row = {k: (v or "").strip() for k, v in row.items() if k}
            if not any(row.values()):
                continue
            sku = row["sku"]
            if not sku:
                errors.append(f"{i}行目: sku が空です")
                continue
            if sku in skus:
                errors.append(f"{i}行目: sku '{sku}' が重複しています")
                continue
            if row["supplier_id"] not in known_suppliers:
                errors.append(f"{i}行目: supplier_id '{row['supplier_id']}' が suppliers.yaml にありません")
            units = _int_or_none(row["units_per_set"], "units_per_set", i, errors)
            if units is None or units < 1:
                errors.append(f"{i}行目: units_per_set は1以上の数値にしてください")
                units = 1
            fee: Decimal | None = None
            if row["referral_fee_rate"]:
                try:
                    raw = row["referral_fee_rate"].rstrip("%")
                    fee = Decimal(raw) / (100 if row["referral_fee_rate"].endswith("%") else 1)
                    if not (Decimal(0) < fee < Decimal(1)):
                        raise InvalidOperation
                except InvalidOperation:
                    errors.append(f"{i}行目: referral_fee_rate は 0.15 か 15% の形式にしてください")
                    fee = None
            skus[sku] = Sku(
                sku=sku,
                asin=row["asin"],
                supplier_id=row["supplier_id"],
                supplier_item_code=row["supplier_item_code"],
                units_per_set=units,
                wholesale_price_incl_tax=_int_or_none(row["wholesale_price_incl_tax"], "wholesale_price_incl_tax", i, errors),
                referral_fee_rate=fee,
                sale_price=_int_or_none(row["sale_price"], "sale_price", i, errors),
                active=row["active"].lower() in TRUE_WORDS,
                listing={c: row.get(c, "") for c in LISTING_COLUMNS},
            )
    return SkuMasterResult(skus, errors)


def load_sku_master_with_fallback(path: Path, last_good: Path, known_suppliers: set[str]) -> SkuMasterResult:
    """CSV にエラーがあれば前回の正常版を使う。errors には今回のエラーを残す（通知用）。"""
    result = parse_sku_master(path, known_suppliers)
    if result.ok:
        last_good.parent.mkdir(parents=True, exist_ok=True)
        last_good.write_bytes(path.read_bytes())
        return result
    if last_good.exists():
        fallback = parse_sku_master(last_good, known_suppliers)
        if fallback.ok:
            return SkuMasterResult(fallback.skus, ["（前回の正常版を使用中）"] + result.errors)
    return SkuMasterResult({}, result.errors)
