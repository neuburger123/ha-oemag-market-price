"""Helpers for the OeMAG tests."""

from datetime import UTC, datetime, timedelta

from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant

from .conftest import EXPORT_STATISTIC

# 2026-10-01 00:00 in Vienna
FIRST_HOUR = datetime(2026, 9, 30, 22, tzinfo=UTC)


async def async_add_feed_in(
    hass: HomeAssistant,
    until: datetime,
    kwh_per_hour: float = 1.0,
    statistic_id: str = EXPORT_STATISTIC,
) -> int:
    """Import an hourly feed-in statistic from FIRST_HOUR up to ``until``."""
    rows: list[StatisticData] = []
    total = 0.0
    start = FIRST_HOUR
    while start < until:
        total += kwh_per_hour
        rows.append(StatisticData(start=start, state=total, sum=total))
        start += timedelta(hours=1)
    async_import_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name="Grid export",
            source="recorder",
            statistic_id=statistic_id,
            unit_class="energy",
            unit_of_measurement="kWh",
        ),
        rows,
    )
    await async_wait_recording_done(hass)
    return len(rows)
