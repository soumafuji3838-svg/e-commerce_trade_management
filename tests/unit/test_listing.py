from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from dropship.domain.listing import ListingRules, check_text, generate_listing
from dropship.domain.sku_master import parse_sku_master

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def rules():
    return ListingRules.from_dict(yaml.safe_load((ROOT / "config/listing.yaml").read_text(encoding="utf-8")))


@pytest.fixture
def skus(settings, fixtures_dir):
    return parse_sku_master(fixtures_dir / "sku_master.csv", set(settings.suppliers)).skus


def test_nicott_example_matches_operations_doc(skus, settings, rules):
    d = generate_listing(skus["NICOTT-KB-3SET"], settings, rules)
    assert d.ok, d.errors
    # 運営文書 2-6 のタイトル例と同じ（73文字）
    assert d.title == ("Nicott（ニコット）キッチンブラシ 3種セット カクちゃん（焼き網・グリルパン用）／"
                       "長さん（シンク・排水口用）／まるちゃん（ざる・おろし金用）")
    assert len(d.title) == 73
    assert d.price == 5690  # (1000×3+693)÷0.65 → 10円切り上げ
    assert len(d.bullets) == 5
    assert d.bullets[2] == "素材：ポリプロピレン／サイズ：約15cm／内容量：3種各1個入り"
    assert "営業日12時までのご注文は翌営業日に出荷手続き" in d.bullets[4]
    assert "・営業日12時までのご注文：翌営業日に出荷手続きを行います。" in d.description
    assert "・営業日12時以降および休業日のご注文：翌々営業日以降の出荷手続きとなります。" in d.description
    assert "当店（SFデリバリー）" in d.description
    assert "・北海道・沖縄・離島へはお届けできません。" in d.description
    assert "■ 仕様" in d.description and "・原産国：日本" in d.description


def test_missing_specs_stop_generation(skus, settings, rules):
    d = generate_listing(skus["SPONGE-5SET"], settings, rules)
    assert not d.ok
    assert any("スペック未確認" in e for e in d.errors)
    assert any("出典" in e for e in d.errors)


def test_ng_words_and_title_length(skus, settings, rules):
    sku = skus["NICOTT-KB-3SET"]
    bad = replace(sku, listing={**sku.listing, "usage_text": "汚れが必ず落ちる最安のブラシです。"})
    d = generate_listing(bad, settings, rules)
    assert any("禁止表現" in e and "最安" in e and "必ず落ちる" in e for e in d.errors)
    long = replace(sku, listing={**sku.listing, "usage_title": "あ" * 60})
    assert any("商品名が" in e for e in generate_listing(long, settings, rules).errors)


def test_set_consistency(skus, settings, rules):
    sku = skus["NICOTT-KB-3SET"]
    same_wrong = replace(sku, listing={**sku.listing, "set_pattern": "same", "set_items": "ブラシ:2"})
    assert any("units_per_set" in e for e in generate_listing(same_wrong, settings, rules).errors)


def test_manual_edit_breaking_shipping_text_is_caught(skus, settings, rules):
    d = generate_listing(skus["NICOTT-KB-3SET"], settings, rules)
    d.bullets[4] = "発送について：ご注文当日に発送します。"  # 実態より早く見せる書き換え
    d.title = d.title.replace("3種セット ", "")
    d.errors = []
    check_text(d, skus["NICOTT-KB-3SET"], rules, settings.suppliers["kaneishi"])
    assert any("5点目" in e for e in d.errors)
    assert any("◯個セット" in e for e in d.errors)


def test_no_wholesale_price(skus, settings, rules):
    sku = replace(skus["NICOTT-KB-3SET"], wholesale_price_incl_tax=None)
    assert any("卸価格" in e for e in generate_listing(sku, settings, rules).errors)


def test_image_warning(skus, settings, rules):
    sku = skus["NICOTT-KB-3SET"]
    d = generate_listing(replace(sku, listing={**sku.listing, "image_reuse_allowed": "unknown"}), settings, rules)
    assert d.ok and any("画像" in w for w in d.warnings)
