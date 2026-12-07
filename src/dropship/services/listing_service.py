"""⑨ 出品文言の生成・下書き保存・承認。"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..domain.listing import ListingDraft, ListingRules, generate_listing
from .context import Context


def load_rules(ctx: Context) -> ListingRules:
    path = ctx.settings.root / "config" / "listing.yaml"
    with path.open(encoding="utf-8") as f:
        return ListingRules.from_dict(yaml.safe_load(f) or {})


@dataclass
class GenerateResult:
    drafts: list[ListingDraft] = field(default_factory=list)
    rejected: list[ListingDraft] = field(default_factory=list)
    summary_csv: Path | None = None


def generate(ctx: Context, skus: list[str] | None = None) -> GenerateResult:
    rules = load_rules(ctx)
    res = GenerateResult()
    out = ctx.settings.paths["outbox"] / "listings"
    out.mkdir(parents=True, exist_ok=True)
    targets = [ctx.skus[s] for s in skus] if skus else list(ctx.skus.values())
    for sku in targets:
        d = generate_listing(sku, ctx.settings, rules)
        if not d.ok:
            res.rejected.append(d)
            ctx.repo.audit("listing", sku.sku, "listing_rejected", {"errors": d.errors})
            continue
        version = _save_draft(ctx, d)
        (out / f"{sku.sku}_v{version}.txt").write_text(render_text(d, version), encoding="utf-8")
        res.drafts.append(d)
    res.summary_csv = _write_summary(out, res)
    return res


def _save_draft(ctx: Context, d: ListingDraft) -> int:
    version = ctx.repo.insert_listing_draft(sku=d.sku, title=d.title, bullets=d.bullets, description=d.description,
                                            price=d.price, report={"warnings": d.warnings})
    ctx.repo.audit("listing", d.sku, "listing_drafted", {"version": version, "price": d.price,
                                                         "warnings": d.warnings})
    return version


def render_text(d: ListingDraft, version: int) -> str:
    lines = [f"SKU: {d.sku}（版 {version}・承認待ち）", f"販売価格（税込）: {d.price:,}円", ""]
    if d.warnings:
        lines += ["【注意】", *[f"- {w}" for w in d.warnings], ""]
    lines += ["【商品名】", d.title, f"（{len(d.title)}文字）", "", "【箇条書き】", *[f"・{b}" for b in d.bullets], "",
              "【商品説明】", d.description, ""]
    return "\n".join(lines)


def _write_summary(out: Path, res: GenerateResult) -> Path:
    path = out / "listings_summary.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["SKU", "結果", "販売価格", "商品名", "箇条書き1", "箇条書き2", "箇条書き3", "箇条書き4", "箇条書き5",
                    "商品説明", "注意・エラー"])
        for d in res.drafts:
            w.writerow([d.sku, "下書き（承認待ち）", d.price, d.title, *d.bullets, d.description, " / ".join(d.warnings)])
        for d in res.rejected:
            w.writerow([d.sku, "作成せず", d.price or "", "", "", "", "", "", "", "", " / ".join(d.errors)])
    return path


def approve(ctx: Context, sku: str, *, by: str) -> int:
    row = ctx.repo.latest_listing_draft(sku)
    if row is None:
        raise ValueError(f"{sku} の下書きがありません")
    if row["status"] != "draft":
        raise ValueError(f"{sku} の最新版（版 {row['version']}）は「{row['status']}」です")
    ctx.repo.set_listing_draft_status(row["id"], "approved", approved_by=by)
    ctx.repo.audit("listing", sku, "listing_approved", {"version": row["version"]}, actor=by)
    return row["version"]


def reject(ctx: Context, sku: str, *, by: str, reason: str) -> None:
    row = ctx.repo.latest_listing_draft(sku, "draft")
    if row is None:
        raise ValueError(f"{sku} の承認待ちの下書きがありません")
    ctx.repo.set_listing_draft_status(row["id"], "rejected")
    ctx.repo.audit("listing", sku, "listing_rejected_by_human", {"version": row["version"], "reason": reason}, actor=by)
