"""Tests for the revenue calculation."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from custom_components.oemag.calc import FeedInHour, compute_revenue, local_month_key
from custom_components.oemag.prices import SOURCE_WEB, MonthPrice

VIENNA = ZoneInfo("Europe/Vienna")
PRICES = {
    "2026-10": MonthPrice(10.0, None, SOURCE_WEB),
    "2026-11": MonthPrice(20.0, None, SOURCE_WEB),
}


def test_month_boundary_uses_local_time() -> None:
    """23:00 UTC on 31 October is already November in Vienna."""
    assert local_month_key(datetime(2026, 10, 31, 22, tzinfo=UTC), VIENNA) == "2026-10"
    assert local_month_key(datetime(2026, 10, 31, 23, tzinfo=UTC), VIENNA) == "2026-11"


def test_compute_revenue() -> None:
    """Each hour uses the price of its month; the total keeps running."""
    hours = [
        FeedInHour(datetime(2026, 10, 31, 22, tzinfo=UTC), 2.0),
        FeedInHour(datetime(2026, 10, 31, 23, tzinfo=UTC), 1.5),
        FeedInHour(datetime(2026, 11, 1, 0, tzinfo=UTC), -0.2),
        FeedInHour(datetime(2026, 12, 1, 10, tzinfo=UTC), 1.0),
    ]

    rows = compute_revenue(hours, PRICES, VIENNA, start_total=5.0)

    assert [r.revenue for r in rows] == [0.2, 0.3, 0.0, 0.2]
    assert [r.total for r in rows] == [5.2, 5.5, 5.5, 5.7]
    assert [r.provisional for r in rows] == [False, False, False, True]
    assert rows[3].month == "2026-12"
    assert rows[3].ct_per_kwh == 20.0


def test_month_without_any_price() -> None:
    """Months before the first known price earn nothing."""
    rows = compute_revenue(
        [FeedInHour(datetime(2026, 9, 1, 10, tzinfo=UTC), 3.0)], PRICES, VIENNA, 0.0
    )

    assert rows[0].revenue == 0.0
    assert rows[0].ct_per_kwh is None
    assert rows[0].provisional is True
