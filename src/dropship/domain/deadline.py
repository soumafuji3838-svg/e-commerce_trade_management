"""営業日・締め時刻・出荷予定日の計算。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import jpholiday


@dataclass(frozen=True)
class BusinessCalendar:
    """土日・日本の祝日・個別休業日を休みとするカレンダー。"""

    extra_holidays: frozenset[date] = frozenset()

    def is_business_day(self, d: date) -> bool:
        if d.weekday() >= 5:
            return False
        if jpholiday.is_holiday(d):
            return False
        return d not in self.extra_holidays

    def next_business_day(self, d: date) -> date:
        d = d + timedelta(days=1)
        while not self.is_business_day(d):
            d += timedelta(days=1)
        return d

    def add_business_days(self, d: date, n: int) -> date:
        for _ in range(n):
            d = self.next_business_day(d)
        return d


def supplier_ship_date(order_placed_at: datetime, cutoff: time, lead_days: int, cal: BusinessCalendar) -> date:
    """仕入先が出荷する予定日。
    営業日の締め時刻までに発注 → その日を起点に lead_days 営業日後。
    締め後・休業日の発注 → 次の営業日を起点にする。
    （運営文書: 12時までは翌営業日、12時以降・休業日は翌々営業日以降）
    """
    d = order_placed_at.date()
    if cal.is_business_day(d) and order_placed_at.time() < cutoff:
        base = d
    else:
        base = cal.next_business_day(d)
    return cal.add_business_days(base, lead_days)


def meets_ship_by(planned_ship_date: date, ship_by: datetime) -> bool:
    return planned_ship_date <= ship_by.date()
