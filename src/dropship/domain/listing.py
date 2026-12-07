"""⑨ 出品文言の生成と表記チェック（運営文書「2. 出品ページテンプレート」に基づく）。

文章はテンプレートへの差し込みのみ。用途の説明文などは人が商品マスタに書く（Q12）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..config import Settings, SupplierConfig
from .models import Sku
from .profit import required_sale_price
from .region import HONSHU, excluded_label

SPEC_FIELDS = {"material": "素材", "size": "サイズ", "content": "内容量", "origin": "原産国"}
SET_LABEL_RE = re.compile(r"\d+(個|種|点)セット")


@dataclass
class ListingRules:
    title_max: int
    bullet_max: int
    description_max: int
    ng_words: tuple[str, ...]
    shipping_note_lines: tuple[str, ...]
    caution_lines: tuple[str, ...]

    @classmethod
    def from_dict(cls, d: dict) -> "ListingRules":
        lim = d.get("limits", {})
        return cls(int(lim.get("title_max_chars", 75)), int(lim.get("bullet_max_chars", 500)),
                   int(lim.get("description_max_chars", 2000)), tuple(d.get("ng_words") or []),
                   tuple(d.get("shipping_note_lines") or []), tuple(d.get("caution_lines") or []))


@dataclass
class ListingDraft:
    sku: str
    title: str = ""
    bullets: list[str] = field(default_factory=list)
    description: str = ""
    price: int | None = None
    errors: list[str] = field(default_factory=list)    # 1つでもあれば下書きにしない
    warnings: list[str] = field(default_factory=list)  # 生成はするが注意

    @property
    def ok(self) -> bool:
        return not self.errors


def parse_set_items(text: str) -> list[tuple[str, int]]:
    """「カクちゃん:1|長さん:1」→ [("カクちゃん", 1), ("長さん", 1)]"""
    items = []
    for part in [p for p in (text or "").split("|") if p.strip()]:
        name, _, n = part.partition(":")
        items.append((name.strip(), int(n) if n.strip() else 1))
    return items


def set_label(sku: Sku, items: list[tuple[str, int]]) -> str:
    pattern = sku.listing.get("set_pattern", "")
    if pattern == "series":
        return f"{len(items)}種セット"
    if pattern == "usage":
        return f"{sum(n for _, n in items)}点セット"
    return f"{sku.units_per_set}個セット" if sku.units_per_set > 1 else ""


def shipping_lines(sup: SupplierConfig, rules: ListingRules) -> list[str]:
    cutoff = f"{sup.cutoff_time.hour}時" + (f"{sup.cutoff_time.minute}分" if sup.cutoff_time.minute else "")
    if sup.lead_days == 1:
        before, after = "翌営業日", "翌々営業日以降"
    else:
        before, after = f"{sup.lead_days}営業日後", f"{sup.lead_days + 1}営業日後以降"
    cutoff_line = f"・営業日{cutoff}までのご注文：{before}に出荷手続きを行います。"
    after_line = f"・営業日{cutoff}以降および休業日のご注文：{after}の出荷手続きとなります。"
    out = []
    for line in rules.shipping_note_lines:
        line = line.replace("{cutoff_line}", cutoff_line).replace("{after_cutoff_line}", after_line)
        out.append(line if line.startswith("・") or line == rules.shipping_note_lines[0] else f"・{line}")
    return out


def bullet5(sup: SupplierConfig) -> str:
    cutoff = f"{sup.cutoff_time.hour}時"
    when = "翌営業日" if sup.lead_days == 1 else f"{sup.lead_days}営業日後"
    return (f"発送について：ご注文確定後、仕入先倉庫より直接お届けします。営業日{cutoff}までのご注文は"
            f"{when}に出荷手続きを行います（詳細は商品説明をご覧ください）。")


def generate_listing(sku: Sku, settings: Settings, rules: ListingRules) -> ListingDraft:
    L = sku.listing
    d = ListingDraft(sku.sku)
    sup = settings.suppliers.get(sku.supplier_id)
    if sup is None:
        d.errors.append(f"仕入先 {sku.supplier_id} の設定がありません")
        return d

    # --- 入力のチェック ---
    for col, label in (("brand_series", "ブランド/シリーズ名"), ("product_name", "商品名"),
                       ("usage_title", "タイトル用の用途"), ("usage_text", "用途・特長の文")):
        if not L.get(col):
            d.errors.append(f"{label}（{col}）が空です")
    missing_specs = [label for col, label in SPEC_FIELDS.items() if not L.get(col)]
    if missing_specs:
        d.errors.append(f"スペック未確認: {'・'.join(missing_specs)}（メーカー公表値のみ記入。推測で埋めない）")
    if not L.get("spec_source"):
        d.errors.append("スペックの出典（spec_source）がありません")
    if L.get("supplier_status") and L.get("supplier_status") != "販売中":
        d.errors.append(f"仕入先の状態が「{L.get('supplier_status')}」です")
    if not sku.active:
        d.errors.append("対応表で出品停止（active=no）です")
    try:
        items = parse_set_items(L.get("set_items", ""))
    except ValueError:
        items = []
        d.errors.append("セット内訳（set_items）の形式が不正です（例: カクちゃん:1|長さん:1）")
    pattern = L.get("set_pattern", "")
    if pattern not in ("same", "series", "usage"):
        d.errors.append("set_pattern は same / series / usage のどれかにしてください")
    if pattern == "same" and items and sum(n for _, n in items) != sku.units_per_set:
        d.errors.append(f"セット内訳の合計（{sum(n for _, n in items)}個）が units_per_set（{sku.units_per_set}）と違います")
    if pattern in ("series", "usage") and len(items) < 2:
        d.errors.append("シリーズ・用途別セットは内訳を2種類以上書いてください")
    if L.get("image_reuse_allowed") != "yes":
        d.warnings.append("画像の転載可否が「可」ではありません。画像は自前で用意してください")

    # --- 価格 ---
    if sku.wholesale_price_incl_tax is None:
        d.errors.append("卸価格が未入力のため販売価格を計算できません")
    else:
        d.price = required_sale_price(
            wholesale_price_incl_tax=sku.wholesale_price_incl_tax, units=sku.units_per_set,
            shipping_fee=settings.fee_tables[sup.fee_table][HONSHU],
            referral_fee_rate=sku.referral_fee_rate or settings.default_referral_fee_rate,
            target_margin_rate=settings.pricing_target_margin_rate, rounding_yen=settings.price_rounding_yen)
        if sku.sale_price and sku.sale_price < d.price:
            d.warnings.append(f"対応表の販売価格 {sku.sale_price}円 が必要販売価格 {d.price}円 を下回っています")

    if d.errors:
        return d

    # --- 文言 ---
    label = set_label(sku, items)
    brand, name = L["brand_series"], L["product_name"]
    d.title = " ".join(x for x in (f"{brand}{name}" if brand.endswith("）") else f"{brand} {name}", label,
                                   L["usage_title"]) if x)
    detail = L.get("usage_detail") or ""
    if not detail:
        if pattern == "same":
            detail = f"まとめ買いしやすい{label}です。複数の場所に分けて置けます。"
        else:
            detail = "、".join(f"{n}" for n, _ in items) + "が入っています。"
    content_line = f"素材：{L['material']}／サイズ：{L['size']}／内容量：{L['content']}"
    fourth = f"色：{L['color']}" if L.get("color") else f"まとめ買いしやすい{label}。用途や場所に合わせてお使いいただけます。"
    d.bullets = [L["usage_text"], detail, content_line, fourth, bullet5(sup)]

    spec = [f"・商品名：{brand}{name}"] + [f"・{lab}：{L[c]}" for c, lab in SPEC_FIELDS.items()]
    parts = [f"{brand}{name}の{label}です。" if label else f"{brand}{name}です。", "",
             "■ 商品について", L["usage_text"], detail, "", "■ 仕様", *spec, ""]
    if L.get("how_to_use"):
        parts += ["■ 使用方法", L["how_to_use"], ""]
    shop = settings.business.get("shop_name", "")
    ship = shipping_lines(sup, rules)
    ex = excluded_label(settings.excluded_regions)
    if ex:
        ship.append(f"・{ex}へはお届けできません。")
    parts += ["■ 発送について", *ship, "",
              "■ ご注意", *[f"・{c.replace('{shop_name}', shop)}" for c in rules.caution_lines]]
    d.description = "\n".join(parts)

    check_text(d, sku, rules, sup)
    return d


def check_text(d: ListingDraft, sku: Sku, rules: ListingRules, sup: SupplierConfig) -> None:
    """生成後（または手で直した後）の表記チェック。"""
    all_text = "\n".join([d.title, *d.bullets, d.description])
    hits = sorted({w for w in rules.ng_words if w and w in all_text})
    if hits:
        d.errors.append(f"禁止表現が含まれています: {'、'.join(hits)}")
    if len(d.title) > rules.title_max:
        d.errors.append(f"商品名が{len(d.title)}文字です（上限{rules.title_max}文字）。usage_title を短くしてください")
    is_set = sku.units_per_set > 1 or len(parse_set_items(sku.listing.get("set_items", ""))) > 1
    if is_set and not SET_LABEL_RE.search(d.title):
        d.errors.append("セット商品なのに商品名に「◯個セット／◯種セット」がありません")
    for i, b in enumerate(d.bullets, start=1):
        if len(b) > rules.bullet_max:
            d.errors.append(f"箇条書き{i}が{len(b)}文字です（上限{rules.bullet_max}文字）")
    if len(d.bullets) != 5:
        d.errors.append("箇条書きは5点にしてください")
    elif d.bullets[4] != bullet5(sup):
        d.errors.append("箇条書き5点目（発送について）が設定と一致しません")
    if len(d.description) > rules.description_max:
        d.errors.append(f"商品説明が{len(d.description)}文字です（上限{rules.description_max}文字）")
