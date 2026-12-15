"""Coordinator: fetches OeMAG prices and writes the revenue statistic."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import partial
import logging
import random
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    get_metadata,
    statistic_during_period,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .calc import FeedInHour, compute_revenue
from .const import (
    CONF_EXPORT_STATISTIC,
    CONF_MANUAL_PRICES,
    CONF_PRICE_URL,
    DOMAIN,
    EVENT_MAX_AGE_MONTHS,
    EVENT_PRICE_PUBLISHED,
    FETCH_AFTER_RELOAD,
    FETCH_ISSUE_AFTER,
    FETCH_RETRY_INTERVAL,
    FETCH_WINDOW_END,
    FETCH_WINDOW_START,
    ISSUE_FETCH_FAILED,
    ISSUE_METER_MISSING,
    ISSUE_PRICE_MISSING,
    PRICE_TIMEZONE,
    PRICE_URL,
    STATISTIC_ID,
    STATISTIC_NAME,
    STATISTIC_UNIT,
)
from .prices import (
    BUILTIN_PRICES,
    EARLIEST_MONTH,
    SOURCE_BUILTIN,
    SOURCE_MANUAL,
    SOURCE_WEB,
    MonthPrice,
    PriceParseError,
    changed_months,
    merge_prices,
    month_key,
    parse_marktpreis_html,
    resolve_price,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1

STATISTIC_METADATA = StatisticMetaData(
    mean_type=StatisticMeanType.NONE,
    has_sum=True,
    name=STATISTIC_NAME,
    source=DOMAIN,
    statistic_id=STATISTIC_ID,
    unit_class=None,
    unit_of_measurement=STATISTIC_UNIT,
)

type OemagConfigEntry = ConfigEntry[OemagCoordinator]


def manual_price_options(
    options: Mapping[str, Any], key: str, ct_per_kwh: float | None
) -> dict[str, Any]:
    """Return entry options with a manual price set or removed."""
    manual = dict(options.get(CONF_MANUAL_PRICES, {}))
    if ct_per_kwh is None:
        manual.pop(key, None)
    else:
        manual[key] = ct_per_kwh
    return {**options, CONF_MANUAL_PRICES: manual}


@dataclass(frozen=True, slots=True)
class OemagData:
    """Values shown by the sensors."""

    latest_month: str | None
    latest_price: MonthPrice | None
    current_month: str
    current_price: MonthPrice | None
    current_provisional: bool
    current_status: str
    revenue_this_month: float
    revenue_last_month: float
    revenue_this_year: float
    revenue_total: float
    last_fetch: datetime | None
    last_calculation: datetime | None


def _price_status(price: MonthPrice | None, provisional: bool) -> str:
    """Return whether a month's price is provisional, final or set by the user."""
    if price is not None and price.source == SOURCE_MANUAL and not provisional:
        return "own"
    return "provisional" if provisional else "final"


def _price_to_json(price: MonthPrice) -> list[Any]:
    return [price.ct_per_kwh, price.basis]


def _prices_from_json(raw: dict[str, list[Any]], source: str) -> dict[str, MonthPrice]:
    return {key: MonthPrice(float(v[0]), v[1], source) for key, v in raw.items()}


class OemagCoordinator(DataUpdateCoordinator[OemagData]):
    """Keep the OeMAG revenue statistic up to date."""

    config_entry: OemagConfigEntry

    def __init__(self, hass: HomeAssistant, entry: OemagConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=None
        )
        self.tz = ZoneInfo(PRICE_TIMEZONE)
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._web: dict[str, MonthPrice] = {}
        self._published: set[str] = set()
        self._used_prices: dict[str, float] | None = None
        self._signature: str | None = None
        self._last_fetch: datetime | None = None
        self._last_fetch_attempt: datetime | None = None
        self._fetch_failures = 0
        self._failing_since: datetime | None = None
        self._fetch_second: int | None = None
        self._last_calculation: datetime | None = None
        self._recalculate_from: datetime | None = None
        self._recalculate_all = False
        self._lock = asyncio.Lock()

    @property
    def export_statistic(self) -> str:
        """Return the statistic of the energy fed into the grid."""
        return self.config_entry.options.get(
            CONF_EXPORT_STATISTIC, self.config_entry.data[CONF_EXPORT_STATISTIC]
        )

    @property
    def price_url(self) -> str:
        """Return the page the prices are read from."""
        return self.config_entry.options.get(CONF_PRICE_URL, PRICE_URL)

    @property
    def start_time(self) -> datetime:
        """Return the first hour of the calculation in UTC."""
        return self._month_start(EARLIEST_MONTH)

    @property
    def prices(self) -> dict[str, MonthPrice]:
        """Return all known prices; manual values win over web over built-in."""
        return merge_prices(BUILTIN_PRICES, self._web, self.manual_prices)

    @property
    def base_prices(self) -> dict[str, MonthPrice]:
        """Return the built-in and downloaded prices without manual ones."""
        return merge_prices(BUILTIN_PRICES, self._web)

    @property
    def manual_prices(self) -> dict[str, MonthPrice]:
        """Return the prices set by the user."""
        raw: dict[str, float] = self.config_entry.options.get(CONF_MANUAL_PRICES, {})
        return {
            key: MonthPrice(float(value), None, SOURCE_MANUAL)
            for key, value in raw.items()
        }

    @property
    def fetch_time(self) -> time:
        """Return the local time of the nightly price download."""
        second = self._fetch_second
        if second is None:
            second = int(FETCH_WINDOW_START.total_seconds())
        return time(second // 3600, second % 3600 // 60, second % 60)

    @property
    def fetch_failures(self) -> int:
        """Return the number of failed price downloads in a row."""
        return self._fetch_failures

    def _local_midnight(self, day: date) -> datetime:
        return dt_util.as_utc(datetime(day.year, day.month, day.day, tzinfo=self.tz))

    def _month_start(self, key: str) -> datetime:
        year, month = (int(part) for part in key.split("-"))
        return self._local_midnight(date(year, month, 1))

    async def async_load(self) -> None:
        """Load prices and state saved by an earlier run."""
        stored = await self._store.async_load() or {}
        self._fetch_second = stored.get("fetch_second")
        if self._fetch_second is None:
            self._fetch_second = random.randint(
                int(FETCH_WINDOW_START.total_seconds()),
                int(FETCH_WINDOW_END.total_seconds()) - 1,
            )
        if failing_since := stored.get("failing_since"):
            self._failing_since = dt_util.parse_datetime(failing_since)
        self._web = _prices_from_json(stored.get("web", {}), SOURCE_WEB)
        self._used_prices = stored.get("used_prices")
        self._signature = stored.get("signature")
        if last_fetch := stored.get("last_fetch"):
            self._last_fetch = dt_util.parse_datetime(last_fetch)

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                "web": {k: _price_to_json(v) for k, v in self._web.items()},
                "used_prices": self._used_prices,
                "fetch_second": self._fetch_second,
                "failing_since": self._failing_since.isoformat()
                if self._failing_since
                else None,
                "signature": self._signature,
                "last_fetch": self._last_fetch.isoformat()
                if self._last_fetch
                else None,
            }
        )

    async def async_remove_data(self) -> None:
        """Remove the statistic and the stored prices."""
        get_instance(self.hass).async_clear_statistics([STATISTIC_ID])
        await self._store.async_remove()

    async def async_request_recalculation(self, from_date: date | None) -> None:
        """Recalculate from a day, or everything when no day is given."""
        if from_date is None:
            self._recalculate_all = True
        else:
            self._add_recalculation(self._local_midnight(from_date))
        await self.async_refresh()

    async def async_set_manual_price(self, key: str, ct_per_kwh: float | None) -> None:
        """Set or remove a manual price; the next update recalculates."""
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            options=manual_price_options(self.config_entry.options, key, ct_per_kwh),
        )
        await self.async_refresh()

    async def async_download_prices(self) -> dict[str, MonthPrice]:
        """Download the prices without using them yet."""
        session = async_get_clientsession(self.hass)
        async with asyncio.timeout(30):
            response = await session.get(self.price_url, raise_for_status=True)
            try:
                html = await response.text()
            except UnicodeDecodeError as err:
                raise PriceParseError("The price page is no readable text") from err
        return parse_marktpreis_html(html)

    async def async_apply_downloaded_prices(
        self, prices: dict[str, MonthPrice], from_date: date
    ) -> None:
        """Use downloaded prices and recalculate from a day."""
        self._store_web_prices(prices)
        self._fetch_succeeded(dt_util.utcnow())
        self._add_recalculation(self._local_midnight(from_date))
        await self.async_refresh()

    async def async_first_refresh(self, _hass: HomeAssistant) -> None:
        """Run the first calculation once Home Assistant has started."""
        await self.async_refresh()

    async def async_scheduled_refresh(self, _now: datetime) -> None:
        """Run the hourly update."""
        await self.async_refresh()

    async def async_scheduled_fetch(self, _now: datetime) -> None:
        """Run an update at the own fetch minute only when a download is due."""
        if self._fetch_due(dt_util.utcnow()):
            await self.async_refresh()

    def _add_recalculation(self, start: datetime) -> None:
        if self._recalculate_from is None or start < self._recalculate_from:
            self._recalculate_from = start

    def _fetch_due(self, now: datetime) -> bool:
        """Download after a start, then once a night at the own fetch time.

        No download after a start or reload within an hour of the last one; a
        failed download is retried with the next hourly update.
        """
        if self._last_fetch_attempt is None:
            if self._last_fetch is None or now - self._last_fetch >= FETCH_AFTER_RELOAD:
                return True
            self._last_fetch_attempt = self._last_fetch
        local = now.astimezone(self.tz)
        if (
            self._last_fetch
            and self._last_fetch.astimezone(self.tz).date() == local.date()
        ):
            return False
        if local.time() < self.fetch_time:
            return False
        return now - self._last_fetch_attempt >= FETCH_RETRY_INTERVAL

    def _fetch_succeeded(self, now: datetime) -> None:
        self._last_fetch = now
        self._fetch_failures = 0
        self._failing_since = None
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_FETCH_FAILED)

    async def _async_update_data(self) -> OemagData:
        async with self._lock:
            now = dt_util.utcnow()
            local_now = now.astimezone(self.tz)
            await self._async_check_meter()
            if self._fetch_due(now) and await self._async_fetch_prices(now):
                previous_month = (local_now.replace(day=1) - timedelta(days=1)).date()
                self._add_recalculation(
                    self._local_midnight(previous_month.replace(day=1))
                )
            prices = self.prices
            if self._used_prices is not None:
                used = {
                    key: MonthPrice(value, None, SOURCE_BUILTIN)
                    for key, value in self._used_prices.items()
                }
                for key in changed_months(used, prices):
                    self._add_recalculation(self._month_start(key))

            signature = self.export_statistic
            requested_all = self._recalculate_all
            requested_from = self._recalculate_from
            full = requested_all or signature != self._signature
            start = requested_from
            if not full and start is None:
                start = await self._async_last_written_hour()
                full = start is None

            await self._async_recalculate(None if full else start)
            # Requests are cleared only after success, so a failed run is redone.
            if self._recalculate_from == requested_from:
                self._recalculate_from = None
            if requested_all:
                self._recalculate_all = False
            self._used_prices = {k: v.ct_per_kwh for k, v in prices.items()}
            self._signature = signature
            self._last_calculation = now
            await self._async_save()
            await self._async_fire_published(local_now)
            self._update_price_issue(local_now)
            return await self._async_build_data(local_now)

    async def _async_check_meter(self) -> None:
        """Fail the update with a repair issue when the meter has no statistic."""
        meter = self.export_statistic
        metadata = await get_instance(self.hass).async_add_executor_job(
            partial(get_metadata, self.hass, statistic_ids={meter})
        )
        if meter in metadata:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_METER_MISSING)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_METER_MISSING,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_METER_MISSING,
            translation_placeholders={"meter": meter},
        )
        raise UpdateFailed(
            translation_domain=DOMAIN,
            translation_key="meter_missing",
            translation_placeholders={"meter": meter},
        )

    async def _async_fetch_prices(self, now: datetime) -> bool:
        """Download the prices; return whether it worked."""
        self._last_fetch_attempt = now
        try:
            web = await self.async_download_prices()
        except (TimeoutError, aiohttp.ClientError, PriceParseError) as err:
            self._fetch_failures += 1
            _LOGGER.warning(
                "Could not read OeMAG prices from %s: %s", self.price_url, err
            )
            if self._failing_since is None:
                self._failing_since = now
            if now - self._failing_since >= FETCH_ISSUE_AFTER:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    ISSUE_FETCH_FAILED,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=ISSUE_FETCH_FAILED,
                    translation_placeholders={
                        "url": self.price_url,
                        "days": str((now - self._failing_since).days),
                    },
                )
            return False
        self._store_web_prices(web)
        self._fetch_succeeded(now)
        return True

    def _store_web_prices(self, web: dict[str, MonthPrice]) -> None:
        """Keep downloaded prices and note the months that are new."""
        known = self.base_prices
        self._published.update(key for key in web if key not in known)
        self._web.update(web)

    def _update_price_issue(self, local_now: datetime) -> None:
        """Warn when the price of the previous month is still missing."""
        previous = (local_now.replace(day=1) - timedelta(days=1)).date()
        key = month_key(previous.year, previous.month)
        if local_now.day >= 20 and key not in self.prices:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                ISSUE_PRICE_MISSING,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_PRICE_MISSING,
                translation_placeholders={"month": key, "url": self.price_url},
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_PRICE_MISSING)

    async def _async_last_written_hour(self) -> datetime | None:
        last = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, STATISTIC_ID, False, {"sum"}
        )
        if not (rows := last.get(STATISTIC_ID)):
            return None
        return dt_util.utc_from_timestamp(rows[0]["start"])

    def _total_before(self, start: datetime) -> float:
        if start <= self.start_time:
            return 0.0
        result = statistic_during_period(
            self.hass, self.start_time, start, STATISTIC_ID, {"change"}, None
        )
        return float(result.get("change") or 0.0)

    def _feed_in_since(self, start: datetime) -> list[FeedInHour]:
        stats = statistics_during_period(
            self.hass,
            start,
            None,
            {self.export_statistic},
            "hour",
            {"energy": "kWh"},
            {"change"},
        )
        return [
            FeedInHour(dt_util.utc_from_timestamp(row["start"]), float(row["change"]))
            for row in stats.get(self.export_statistic, [])
            if row.get("change") is not None
        ]

    async def _async_recalculate(self, start: datetime | None) -> None:
        """Rewrite the statistic from ``start``; ``None`` rewrites everything."""
        instance = get_instance(self.hass)
        if start is None:
            instance.async_clear_statistics([STATISTIC_ID])
            await instance.async_block_till_done()
            start = self.start_time
            total = 0.0
        else:
            start = max(start, self.start_time)
            total = await instance.async_add_executor_job(self._total_before, start)

        hours = await instance.async_add_executor_job(self._feed_in_since, start)
        rows = compute_revenue(hours, self.prices, self.tz, total)
        _LOGGER.debug(
            "Writing %s hours of %s from %s (start total %.2f)",
            len(rows),
            STATISTIC_ID,
            start,
            total,
        )
        if not rows:
            return
        async_add_external_statistics(
            self.hass,
            STATISTIC_METADATA,
            [StatisticData(start=r.start, state=r.revenue, sum=r.total) for r in rows],
        )
        await instance.async_block_till_done()

    async def _async_fire_published(self, local_now: datetime) -> None:
        """Fire an event for each newly published month, with its revenue."""
        published, self._published = sorted(self._published), set()
        index = local_now.year * 12 + local_now.month - 1 - EVENT_MAX_AGE_MONTHS
        oldest = month_key(index // 12, index % 12 + 1)
        prices = self.base_prices
        for key in published:
            if key < oldest or key not in prices:
                continue
            year, month = (int(part) for part in key.split("-"))
            start = self._month_start(key)
            end = self._month_start(month_key(year + month // 12, month % 12 + 1))
            revenue = await get_instance(self.hass).async_add_executor_job(
                self._month_revenue, start, end
            )
            price = prices[key]
            self.hass.bus.async_fire(
                EVENT_PRICE_PUBLISHED,
                {
                    "month": key,
                    "price": price.ct_per_kwh,
                    "basis": price.basis,
                    "revenue": revenue,
                },
            )

    def _month_revenue(self, start: datetime, end: datetime) -> float:
        """Calculate a month's revenue from the meter, not the written statistic.

        The statistic may not be committed yet right after it was written.
        """
        hours = [hour for hour in self._feed_in_since(start) if hour.start < end]
        rows = compute_revenue(hours, self.prices, self.tz, 0.0)
        return round(sum(row.revenue for row in rows), 2)

    def _revenue_between(self, start: datetime, end: datetime) -> float:
        result = statistic_during_period(
            self.hass, start, end, STATISTIC_ID, {"change"}, None
        )
        return round(float(result.get("change") or 0.0), 2)

    async def _async_build_data(self, local_now: datetime) -> OemagData:
        prices = self.prices
        published = self.base_prices
        current_key = month_key(local_now.year, local_now.month)
        current_price, provisional = resolve_price(prices, current_key)
        latest_key = max(published) if published else None

        month_start = local_now.date().replace(day=1)
        previous_start = (month_start - timedelta(days=1)).replace(day=1)
        year_start = month_start.replace(month=1)
        now = dt_util.as_utc(local_now)

        def revenues() -> tuple[float, float, float, float]:
            return (
                self._revenue_between(self._local_midnight(month_start), now),
                self._revenue_between(
                    self._local_midnight(previous_start),
                    self._local_midnight(month_start),
                ),
                self._revenue_between(self._local_midnight(year_start), now),
                self._revenue_between(self.start_time, now),
            )

        this_month, last_month, this_year, total = await get_instance(
            self.hass
        ).async_add_executor_job(revenues)

        return OemagData(
            latest_month=latest_key,
            latest_price=published[latest_key] if latest_key else None,
            current_month=current_key,
            current_price=current_price,
            current_provisional=provisional,
            current_status=_price_status(current_price, provisional),
            revenue_this_month=this_month,
            revenue_last_month=last_month,
            revenue_this_year=this_year,
            revenue_total=total,
            last_fetch=self._last_fetch,
            last_calculation=self._last_calculation,
        )
