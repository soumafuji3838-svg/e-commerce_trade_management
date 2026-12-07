from datetime import date, datetime, time

from dropship.domain.deadline import BusinessCalendar, meets_ship_by, supplier_ship_date

CUTOFF = time(12, 0)
cal = BusinessCalendar()


def test_before_cutoff_ships_next_business_day():
    # 2027-01-06（水）11:59 → 1/7（木）
    assert supplier_ship_date(datetime(2027, 1, 6, 11, 59), CUTOFF, 1, cal) == date(2027, 1, 7)


def test_after_cutoff_ships_day_after_next():
    # 2027-01-06（水）12:00 → 1/8（金）
    assert supplier_ship_date(datetime(2027, 1, 6, 12, 0), CUTOFF, 1, cal) == date(2027, 1, 8)


def test_friday_after_cutoff_skips_weekend_and_holiday():
    # 2027-01-08（金）13:00 → 起点 1/12（火、1/11は成人の日） → 1/13（水）
    assert supplier_ship_date(datetime(2027, 1, 8, 13, 0), CUTOFF, 1, cal) == date(2027, 1, 13)


def test_new_year_and_supplier_holidays():
    c = BusinessCalendar(frozenset({date(2026, 12, 31), date(2027, 1, 4)}))
    # 2026-12-31（木・仕入先休業）10:00、1/1祝日、1/2-3週末、1/4仕入先休業 → 起点 1/5 → 1/6
    assert supplier_ship_date(datetime(2026, 12, 31, 10, 0), CUTOFF, 1, c) == date(2027, 1, 6)


def test_meets_ship_by():
    assert meets_ship_by(date(2027, 1, 7), datetime(2027, 1, 7, 23, 59))
    assert not meets_ship_by(date(2027, 1, 8), datetime(2027, 1, 7, 23, 59))
