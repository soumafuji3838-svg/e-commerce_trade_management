import pytest

from dropship.domain.region import HOKKAIDO, HONSHU, OKINAWA, REMOTE_ISLAND, UNKNOWN, classify_region


@pytest.mark.parametrize("postal,expected", [
    ("530-0001", HONSHU),
    ("０６０－０００１", HOKKAIDO),
    ("900-0001", OKINAWA),
    ("9071801", OKINAWA),
    ("100-0001", HONSHU),
])
def test_classify_by_postal(postal, expected):
    assert classify_region(postal, None) == expected


def test_remote_island_prefix_wins():
    assert classify_region("100-1101", None, ("1001",)) == REMOTE_ISLAND


def test_fallback_to_state_and_unknown():
    assert classify_region(None, "北海道") == HOKKAIDO
    assert classify_region("12-34", None) == UNKNOWN
    assert classify_region(None, None) == UNKNOWN
