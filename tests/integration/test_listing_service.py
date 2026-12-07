from dataclasses import replace

import pytest

from dropship.services import listing_service
from tests.helpers import make_ctx


def test_generate_approve(settings, fixtures_dir, tmp_path):
    s = replace(settings, paths={**settings.paths, "outbox": tmp_path / "out"})
    ctx = make_ctx(s, fixtures_dir, [])
    r = listing_service.generate(ctx)
    assert [d.sku for d in r.drafts] == ["NICOTT-KB-3SET"]
    assert {d.sku for d in r.rejected} == {"SPONGE-5SET", "INACTIVE-1"}
    txt = (tmp_path / "out/listings/NICOTT-KB-3SET_v1.txt").read_text(encoding="utf-8")
    assert "5,690円" in txt and "承認待ち" in txt
    assert "作成せず" in r.summary_csv.read_text(encoding="utf-8-sig")
    assert listing_service.approve(ctx, "NICOTT-KB-3SET", by="運用者A") == 1
    with pytest.raises(ValueError):
        listing_service.approve(ctx, "NICOTT-KB-3SET", by="運用者A")
    listing_service.generate(ctx, ["NICOTT-KB-3SET"])  # 新しい版
    listing_service.reject(ctx, "NICOTT-KB-3SET", by="運用者A", reason="用途の文を直す")
    trail = [a["action"] for a in ctx.repo.audit_trail("listing", "NICOTT-KB-3SET")]
    assert trail == ["listing_drafted", "listing_approved", "listing_drafted", "listing_rejected_by_human"]
