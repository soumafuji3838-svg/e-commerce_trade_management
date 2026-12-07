"""設定ファイル（config/*.yaml）の読み込みと検証。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml


class ConfigError(Exception):
    pass


def _dec(v: Any) -> Decimal:
    return Decimal(str(v))


@dataclass(frozen=True)
class SupplierConfig:
    id: str
    name: str
    order_method: str
    cutoff_time: time
    lead_days: int
    stock_mode: str  # quantity | status_only
    stock_max_age_hours: int
    fee_table: str
    carrier: str
    holidays: frozenset[date] = frozenset()


@dataclass(frozen=True)
class CarrierConfig:
    id: str
    name: str
    amazon_code: str
    tracking_pattern: str


@dataclass(frozen=True)
class Settings:
    root: Path
    dry_run: bool
    timezone: str
    paths: dict[str, Path]
    min_margin_rate: Decimal
    min_margin_rate_by_region: dict[str, Decimal]
    default_referral_fee_rate: Decimal
    return_reserve_rate: Decimal
    report_return_reserve_rate: Decimal
    pricing_target_margin_rate: Decimal
    price_rounding_yen: int
    max_order_total_jpy: int
    repeat_window_hours: int
    repeat_max_orders: int
    auto_scope: str
    default_listing_quantity: int
    on_margin_breach: str
    fetch_overlap_minutes: int
    max_retries: int
    notify_channel: str
    pii_retention_days: int
    pii_fallback_delivery_days: int
    business: dict[str, Any]
    suppliers: dict[str, SupplierConfig]
    fee_tables: dict[str, dict[str, int]]
    remote_island_postal_prefixes: tuple[str, ...]
    excluded_regions: frozenset[str]
    carriers: dict[str, CarrierConfig]
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    def margin_threshold(self, region: str) -> Decimal:
        return self.min_margin_rate_by_region.get(region, self.min_margin_rate)


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"設定ファイルがありません: {path}")
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"設定ファイルの形式が不正です: {path}")
    return data


def _parse_time(s: str) -> time:
    try:
        h, m = str(s).split(":")
        return time(int(h), int(m))
    except Exception as e:  # noqa: BLE001
        raise ConfigError(f"時刻の形式が不正です（HH:MM）: {s}") from e


def load_settings(root: Path | str = ".") -> Settings:
    root = Path(root).resolve()
    cfg = root / "config"
    s = _load_yaml(cfg / "settings.yaml")
    biz_path = cfg / "business.yaml"
    business = _load_yaml(biz_path if biz_path.exists() else cfg / "business.example.yaml")
    sup = _load_yaml(cfg / "suppliers.yaml")
    fees = _load_yaml(cfg / "shipping_fees.yaml")
    car = _load_yaml(cfg / "carriers.yaml")

    try:
        profit = s["profit"]
        review = s["review"]
        suppliers = {
            sid: SupplierConfig(
                id=sid,
                name=v["name"],
                order_method=v["order_method"],
                cutoff_time=_parse_time(v["cutoff_time"]),
                lead_days=int(v["lead_days"]),
                stock_mode=v["stock_mode"],
                stock_max_age_hours=int(v["stock_max_age_hours"]),
                fee_table=v["fee_table"],
                carrier=v["carrier"],
                holidays=frozenset(date.fromisoformat(str(d)) for d in v.get("holidays") or []),
            )
            for sid, v in (sup.get("suppliers") or {}).items()
        }
        carriers = {
            cid: CarrierConfig(cid, v["name"], str(v["amazon_code"]), v["tracking_pattern"])
            for cid, v in (car.get("carriers") or {}).items()
        }
        settings = Settings(
            root=root,
            dry_run=bool(s.get("dry_run", True)),
            timezone=s.get("timezone", "Asia/Tokyo"),
            paths={k: (root / v) for k, v in s["paths"].items()},
            min_margin_rate=_dec(profit["min_margin_rate"]),
            min_margin_rate_by_region={k: _dec(v) for k, v in (profit.get("min_margin_rate_by_region") or {}).items()},
            default_referral_fee_rate=_dec(profit["default_referral_fee_rate"]),
            return_reserve_rate=_dec(profit["return_reserve_rate"]),
            report_return_reserve_rate=_dec(profit["report_return_reserve_rate"]),
            pricing_target_margin_rate=_dec(profit["pricing_target_margin_rate"]),
            price_rounding_yen=int(profit["price_rounding_yen"]),
            max_order_total_jpy=int(review["max_order_total_jpy"]),
            repeat_window_hours=int(review["repeat_window_hours"]),
            repeat_max_orders=int(review["repeat_max_orders"]),
            auto_scope=review["auto_scope"],
            default_listing_quantity=int(s["inventory"]["default_listing_quantity"]),
            on_margin_breach=s["inventory"]["on_margin_breach"],
            fetch_overlap_minutes=int(s["amazon"]["fetch_overlap_minutes"]),
            max_retries=int(s["amazon"]["max_retries"]),
            notify_channel=s["notify"]["channel"],
            pii_retention_days=int(s["pii"]["retention_days_after_delivery"]),
            pii_fallback_delivery_days=int(s["pii"]["fallback_delivery_days"]),
            business=business,
            suppliers=suppliers,
            fee_tables={k: {r: int(y) for r, y in v.items()} for k, v in (fees.get("fee_tables") or {}).items()},
            remote_island_postal_prefixes=tuple(str(p) for p in fees.get("remote_island_postal_prefixes") or []),
            excluded_regions=frozenset((s.get("shipping") or {}).get("excluded_regions") or []),
            carriers=carriers,
            raw=s,
        )
    except KeyError as e:
        raise ConfigError(f"設定項目が足りません: {e}") from e

    _validate(settings)
    return settings


def _validate(s: Settings) -> None:
    if not (Decimal(0) < s.min_margin_rate < Decimal(1)):
        raise ConfigError("profit.min_margin_rate は 0〜1 の値にしてください")
    bad = s.excluded_regions - {"hokkaido", "okinawa", "remote_island"}
    if bad:
        raise ConfigError(f"shipping.excluded_regions に使えない値があります: {', '.join(sorted(bad))}")
    if s.on_margin_breach not in ("notify", "pause_listing"):
        raise ConfigError("inventory.on_margin_breach は notify か pause_listing です")
    if not s.business.get("ship_from_name"):
        raise ConfigError("business.yaml の ship_from_name（送り主名）は必須です")
    for sup in s.suppliers.values():
        if sup.fee_table not in s.fee_tables:
            raise ConfigError(f"仕入先 {sup.id} の fee_table '{sup.fee_table}' が shipping_fees.yaml にありません")
        if sup.carrier not in s.carriers:
            raise ConfigError(f"仕入先 {sup.id} の carrier '{sup.carrier}' が carriers.yaml にありません")
        if sup.stock_mode not in ("quantity", "status_only"):
            raise ConfigError(f"仕入先 {sup.id} の stock_mode が不正です")
        if sup.order_method not in ("manual", "csv", "email", "api"):
            raise ConfigError(f"仕入先 {sup.id} の order_method が不正です")
