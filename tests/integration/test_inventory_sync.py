from dataclasses import replace
from datetime import datetime

import pytest

from dropship.services.inventory_sync import import_supplier_status_inbox, sync_listings
from tests.helpers import make_ctx


@pytest.fixture
def ctx(settings, fixtures_dir, tmp_path):
    s = replace(settings, paths={**settings.paths, "inbox": tmp_path / "in"})
    (tmp_path / "in").mkdir()
    return make_ctx(s, fixtures_dir, [], dry_run=False)


def snap(ctx, sku, status="on_sale", price=None, when="2027-01-06T09:00:00+09:00", qty=None):
    ctx.repo.add_snapshot(sku=sku, observed_at=datetime.fromisoformat(when), source="csv", sale_status=status,
                          quantity=qty, wholesale_price_incl_tax=price)


def test_quantities(ctx):
    snap(ctx, "NICOTT-KB-3SET")
    snap(ctx, "SPONGE-5SET", status="discontinued")
    r = sync_listings(ctx)
    q = ctx.amazon.quantities
    assert q["NICOTT-KB-3SET"] == 3          # 販売中 → 既定の在庫数
    assert q["SPONGE-5SET"] == 0             # 販売終了 → 0
    assert q["INACTIVE-1"] == 0              # 対応表で停止
    assert len(r.changed) == 3
    # 変化がなければ送らない
    ctx.amazon.quantities.clear()
    assert sync_listings(ctx).changed == [] and ctx.amazon.quantities == {}


def test_stale_status_goes_to_zero(ctx):
    snap(ctx, "NICOTT-KB-3SET", when="2026-12-29T09:00:00+09:00")  # 8日前
    sync_listings(ctx)
    assert ctx.amazon.quantities["NICOTT-KB-3SET"] == 0


def test_price_up_notifies_but_keeps_listing(ctx):
    snap(ctx, "NICOTT-KB-3SET", price=1200)  # 1000 → 1200円
    r = sync_listings(ctx)
    assert ctx.amazon.quantities["NICOTT-KB-3SET"] == 3   # 既定は通知のみ
    text = "\n".join(r.alerts)
    assert "1000円 → 1200円" in text and "必要販売価格は 6610円" in text  # (1200×3+693)÷0.65=6604.6 → 6610
    assert "利益率" in text
    # 同じ注意は繰り返し通知しない
    n = len(ctx.notifier.sent)
    sync_listings(ctx)
    assert len(ctx.notifier.sent) == n


def test_pause_on_margin_breach(ctx):
    ctx.settings = replace(ctx.settings, on_margin_breach="pause_listing")
    snap(ctx, "NICOTT-KB-3SET", price=1200)
    sync_listings(ctx)
    assert ctx.amazon.quantities["NICOTT-KB-3SET"] == 0


def test_dry_run_does_not_write(ctx):
    ctx.repo.dry_run = True
    snap(ctx, "NICOTT-KB-3SET")
    r = sync_listings(ctx)
    assert ctx.amazon.quantities == {} and len(r.changed) == 3
    assert "ドライラン" in ctx.notifier.sent[0][1]


def test_csv_import(ctx, tmp_path):
    (tmp_path / "in" / "supplier_status_0107.csv").write_text(
        "SKU,販売状況,卸価格,在庫数,確認日時\nNICOTT-KB-3SET,販売中,1000,,2027-01-06 09:00\n"
        "SPONGE-5SET,なし,,,\nNOPE,販売中,,,\n", encoding="utf-8")
    r = import_supplier_status_inbox(ctx)
    assert r.imported == 1 and len(r.errors) == 2
    assert ctx.repo.latest_snapshot("NICOTT-KB-3SET")["sale_status"] == "on_sale"
