from decimal import Decimal


def test_load_settings(settings):
    assert settings.dry_run is True
    assert settings.min_margin_rate == Decimal("0.20")
    assert settings.return_reserve_rate == Decimal("0")
    assert settings.suppliers["kaneishi"].stock_mode == "status_only"
    assert settings.fee_tables["kaneishi"]["hokkaido"] == 990
    assert settings.margin_threshold("hokkaido") == Decimal("0.20")
    assert settings.excluded_regions == {"hokkaido", "okinawa", "remote_island"}
