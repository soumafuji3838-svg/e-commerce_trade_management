from decimal import Decimal

from dropship.domain.sku_master import load_sku_master_with_fallback, parse_sku_master


def test_parse_fixture(fixtures_dir):
    r = parse_sku_master(fixtures_dir / "sku_master.csv", {"kaneishi"})
    assert r.ok, r.errors
    s = r.skus["NICOTT-KB-3SET"]
    assert s.units_per_set == 3 and s.wholesale_price_incl_tax == 1000
    assert s.referral_fee_rate == Decimal("0.15")
    assert r.skus["SPONGE-5SET"].referral_fee_rate is None
    assert r.skus["INACTIVE-1"].active is False


def test_errors_are_reported(tmp_path):
    p = tmp_path / "m.csv"
    p.write_text(
        "sku,asin,supplier_id,supplier_item_code,units_per_set,wholesale_price_incl_tax,referral_fee_rate,sale_price,active\n"
        "A,X,kaneishi,1,0,abc,15%,1000,yes\n"
        "A,X,kaneishi,1,1,100,,1000,yes\n"
        "B,X,unknown,1,1,100,2,1000,yes\n",
        encoding="utf-8",
    )
    r = parse_sku_master(p, {"kaneishi"})
    text = "\n".join(r.errors)
    assert "units_per_set" in text and "数値ではありません" in text
    assert "重複" in text and "suppliers.yaml" in text and "referral_fee_rate" in text


def test_missing_columns(tmp_path):
    p = tmp_path / "m.csv"
    p.write_text("sku,asin\nA,B\n", encoding="utf-8")
    assert "必須の列" in parse_sku_master(p, set()).errors[0]


def test_fallback_to_last_good(tmp_path, fixtures_dir):
    master, last_good = tmp_path / "m.csv", tmp_path / "db" / "last.csv"
    master.write_bytes((fixtures_dir / "sku_master.csv").read_bytes())
    assert load_sku_master_with_fallback(master, last_good, {"kaneishi"}).ok
    master.write_text("broken\n", encoding="utf-8")
    r = load_sku_master_with_fallback(master, last_good, {"kaneishi"})
    assert "NICOTT-KB-3SET" in r.skus
    assert r.errors[0].startswith("（前回の正常版")
