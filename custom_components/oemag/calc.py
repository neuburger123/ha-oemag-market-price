"""Revenue calculation: hourly feed-in times the OeMAG price of the month.

This module has no Home Assistant imports so it can be tested on its own.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, tzinfo

from .prices import MonthPrice, month_key, resolve_price


@dataclass(frozen=True, slots=True)
class FeedInHour:
    """Energy fed into the grid in one hour (start in UTC)."""

    start: datetime
    kwh: float


@dataclass(frozen=True, slots=True)
class RevenueHour:
    """Revenue of one hour and the running total."""

    start: datetime
    revenue: float
    total: float
    month: str
    ct_per_kwh: float | None
    provisional: bool


def local_month_key(start: datetime, tz: tzinfo) -> str:
    """Return the month key of a UTC timestamp in the given time zone."""
    local = start.astimezone(tz)
    return month_key(local.year, local.month)


def compute_revenue(
    hours: Iterable[FeedInHour],
    prices: Mapping[str, MonthPrice],
    tz: tzinfo,
    start_total: float,
) -> list[RevenueHour]:
    """Return revenue rows with a running total starting at ``start_total``.

    Negative feed-in (meter corrections) is treated as zero.
    """
    result: list[RevenueHour] = []
    total = start_total
    resolved: dict[str, tuple[MonthPrice | None, bool]] = {}
    for hour in hours:
        key = local_month_key(hour.start, tz)
        if key not in resolved:
            resolved[key] = resolve_price(prices, key)
        price, provisional = resolved[key]
        ct = None if price is None else price.ct_per_kwh
        revenue = 0.0 if ct is None else round(max(hour.kwh, 0.0) * ct / 100, 6)
        total = round(total + revenue, 6)
        result.append(RevenueHour(hour.start, revenue, total, key, ct, provisional))
    return result
