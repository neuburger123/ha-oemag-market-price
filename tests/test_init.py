"""Tests for setup, statistic and actions of the OeMAG integration."""

from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import aiohttp
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.oemag.const import (
    CONF_EXPORT_STATISTIC,
    CONF_PRICE_URL,
    DOMAIN,
    EVENT_PRICE_PUBLISHED,
    ISSUE_FETCH_FAILED,
    ISSUE_METER_MISSING,
    ISSUE_PRICE_MISSING,
    PRICE_URL,
    RUN_MINUTE,
    STATISTIC_ID,
    OemagService,
    OemagServiceArgument,
)
from custom_components.oemag.coordinator import _price_status
from custom_components.oemag.diagnostics import async_get_config_entry_diagnostics
from custom_components.oemag.prices import SOURCE_MANUAL, SOURCE_WEB, MonthPrice
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistic_during_period
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, STATE_UNAVAILABLE
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .common import FIRST_HOUR, async_add_feed_in

VIENNA = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 12, 12, 9, 20, tzinfo=UTC)
LAST_FULL_HOUR = datetime(2026, 12, 12, 9, tzinfo=UTC)
# 2026-12-01 00:00 in Vienna
DECEMBER = datetime(2026, 11, 30, 23, tzinfo=UTC)
PRICE_NOVEMBER = 0.14874
MARKET_PRICE = "sensor.oemag_market_price"


async def _revenue(hass: HomeAssistant, start: datetime, end: datetime) -> float:
    result = await get_instance(hass).async_add_executor_job(
        statistic_during_period, hass, start, end, STATISTIC_ID, {"change"}, None
    )
    return round(result["change"], 4)


def _hours(start: datetime, end: datetime) -> int:
    return int((end - start) / timedelta(hours=1))


@pytest.fixture
async def setup_integration(
    recorder_mock: None,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    mock_price_page: None,
) -> MockConfigEntry:
    """Set up the integration with a feed-in of 1 kWh per hour."""
    freezer.move_to(NOW)
    await async_add_feed_in(hass, LAST_FULL_HOUR)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    return mock_config_entry


async def test_setup_writes_statistic(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """All hours are priced; December uses the November price provisionally."""
    assert setup_integration.state is ConfigEntryState.LOADED

    hours = _hours(FIRST_HOUR, LAST_FULL_HOUR)
    assert await _revenue(hass, FIRST_HOUR, LAST_FULL_HOUR) == round(
        hours * PRICE_NOVEMBER, 4
    )

    december = _hours(DECEMBER, LAST_FULL_HOUR)
    state = hass.states.get("sensor.oemag_revenue_this_month")
    assert state is not None
    assert float(state.state) == round(december * PRICE_NOVEMBER, 2)
    assert state.attributes["provisional"] is True

    total = hass.states.get("sensor.oemag_revenue_total")
    assert total is not None
    assert float(total.state) == round(hours * PRICE_NOVEMBER, 2)
    assert total.attributes["provisional"] is True

    price = hass.states.get(MARKET_PRICE)
    assert price is not None
    assert float(price.state) == 14.874
    assert price.attributes["month"] == "2026-11"

    current = hass.states.get("sensor.oemag_current_price")
    assert current is not None
    assert current.attributes == current.attributes | {
        "month": "2026-12",
        "provisional": True,
    }


async def test_set_price_recalculates_month(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A manual price replaces the provisional one."""
    await hass.services.async_call(
        DOMAIN,
        OemagService.SET_PRICE,
        {OemagServiceArgument.MONTH: "2026-12", OemagServiceArgument.PRICE: 10.0},
        blocking=True,
    )
    await async_wait_recording_done(hass)

    december = _hours(DECEMBER, LAST_FULL_HOUR)
    assert await _revenue(hass, DECEMBER, LAST_FULL_HOUR) == round(december * 0.1, 4)
    assert await _revenue(hass, FIRST_HOUR, DECEMBER) == round(
        _hours(FIRST_HOUR, DECEMBER) * PRICE_NOVEMBER, 4
    )
    total = hass.states.get("sensor.oemag_revenue_total")
    assert total is not None
    assert float(total.state) == round(
        _hours(FIRST_HOUR, DECEMBER) * PRICE_NOVEMBER + december * 0.1, 2
    )
    state = hass.states.get("sensor.oemag_current_price")
    assert state is not None
    assert float(state.state) == 10.0
    assert state.attributes["provisional"] is False


async def test_recalculate_everything(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A full recalculation gives the same total."""
    before = await _revenue(hass, FIRST_HOUR, LAST_FULL_HOUR)

    await hass.services.async_call(DOMAIN, OemagService.RECALCULATE, {}, blocking=True)
    await async_wait_recording_done(hass)

    assert await _revenue(hass, FIRST_HOUR, LAST_FULL_HOUR) == before


async def test_hourly_update_appends(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_integration: MockConfigEntry,
) -> None:
    """New feed-in hours are added on the hourly run."""
    end = LAST_FULL_HOUR + timedelta(hours=1)
    run_at = end + timedelta(minutes=RUN_MINUTE)
    await async_add_feed_in(hass, end)
    freezer.move_to(run_at)
    await setup_integration.runtime_data.async_scheduled_refresh(run_at)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    assert await _revenue(hass, FIRST_HOUR, end) == round(
        _hours(FIRST_HOUR, end) * PRICE_NOVEMBER, 4
    )


async def test_price_download_fails(
    recorder_mock: None,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    issue_registry: ir.IssueRegistry,
) -> None:
    """Built-in prices are used and a repair issue appears."""
    aioclient_mock.get(PRICE_URL, exc=aiohttp.ClientError)
    freezer.move_to(NOW)
    await async_add_feed_in(hass, LAST_FULL_HOUR)
    mock_config_entry.add_to_hass(hass)
    with patch("custom_components.oemag.coordinator.FETCH_ISSUE_AFTER", timedelta(0)):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    state = hass.states.get(MARKET_PRICE)
    assert state is not None
    assert state.state == "14.874"
    assert state.attributes["source"] == "builtin"
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_FETCH_FAILED) is not None


async def test_unload_and_remove(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Removing the entry removes the statistic."""
    assert await hass.config_entries.async_remove(setup_integration.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    result = await get_instance(hass).async_add_executor_job(
        statistic_during_period,
        hass,
        FIRST_HOUR,
        LAST_FULL_HOUR,
        STATISTIC_ID,
        {"change"},
        None,
    )
    assert result.get("change") is None


async def test_first_calculation_waits_for_start(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    mock_price_page: None,
) -> None:
    """Setup during startup does not calculate until Home Assistant has started."""
    freezer.move_to(NOW)
    await async_add_feed_in(hass, LAST_FULL_HOUR)
    hass.set_state(CoreState.not_running)
    mock_config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    state = hass.states.get(MARKET_PRICE)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE

    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    assert hass.states.get(MARKET_PRICE).state == "14.874"
    assert await _revenue(hass, FIRST_HOUR, LAST_FULL_HOUR) == round(
        _hours(FIRST_HOUR, LAST_FULL_HOUR) * PRICE_NOVEMBER, 4
    )


async def test_nightly_fetch_time(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Each installation downloads at its own time between 03:00 and 06:00."""
    coordinator = setup_integration.runtime_data
    fetch_time = coordinator.fetch_time
    assert time(3) <= fetch_time < time(6)

    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()

    assert setup_integration.runtime_data.fetch_time == fetch_time


async def test_fetch_once_per_night_and_retry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Prices are downloaded once a night; a failure is retried an hour later."""
    coordinator = setup_integration.runtime_data
    fetch_time = coordinator.fetch_time
    assert aioclient_mock.call_count == 1

    async def run_at(moment: datetime) -> None:
        freezer.move_to(moment)
        await coordinator.async_scheduled_refresh(moment)
        await hass.async_block_till_done()

    await run_at(NOW + timedelta(hours=1))
    assert aioclient_mock.call_count == 1

    night = dt_util.as_utc(datetime.combine(date(2026, 12, 13), fetch_time, VIENNA))
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRICE_URL, exc=aiohttp.ClientError)
    await run_at(night)
    assert aioclient_mock.call_count == 1

    aioclient_mock.clear_requests()
    aioclient_mock.get(PRICE_URL, text="<p>Marktpreise 2026</p>")
    await run_at(night + timedelta(hours=1))
    assert aioclient_mock.call_count == 1


async def test_hourly_listeners(
    recorder_mock: None,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_price_page: None,
) -> None:
    """The update runs at minute 7 and at the own minute of the price download."""
    mock_config_entry.add_to_hass(hass)
    with patch(
        "custom_components.oemag.async_track_time_change", return_value=lambda: None
    ) as track:
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    fetch_time = mock_config_entry.runtime_data.fetch_time
    times = [
        (call.kwargs["minute"], call.kwargs["second"]) for call in track.mock_calls
    ]
    assert sorted(times) == sorted(
        [(RUN_MINUTE, 0), (fetch_time.minute, fetch_time.second)]
    )
    assert all("hour" not in call.kwargs for call in track.mock_calls)


async def test_download_makes_provisional_month_final(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    price_page: str,
) -> None:
    """A newly published price replaces the provisional one of its month."""
    december_hours = _hours(DECEMBER, LAST_FULL_HOUR)
    assert await _revenue(hass, DECEMBER, LAST_FULL_HOUR) == round(
        december_hours * PRICE_NOVEMBER, 4
    )
    coordinator = setup_integration.runtime_data
    night = dt_util.as_utc(
        datetime.combine(date(2026, 12, 13), coordinator.fetch_time, VIENNA)
    )
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        PRICE_URL,
        text=price_page.replace(
            "</tbody>",
            "<tr><td>Dezember</td><td>10,000 ct/kWh</td><td>-</td><td></td><td></td></tr></tbody>",
        ),
    )

    freezer.move_to(night)
    await coordinator.async_scheduled_refresh(night)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    assert await _revenue(hass, DECEMBER, LAST_FULL_HOUR) == round(
        december_hours * 0.1, 4
    )
    assert await _revenue(hass, FIRST_HOUR, DECEMBER) == round(
        _hours(FIRST_HOUR, DECEMBER) * PRICE_NOVEMBER, 4
    )


async def test_meter_change_recalculates_all(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Another meter replaces the whole statistic."""
    await async_add_feed_in(
        hass, LAST_FULL_HOUR, kwh_per_hour=2.0, statistic_id="sensor.other_export"
    )
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            CONF_EXPORT_STATISTIC: "sensor.other_export",
            CONF_PRICE_URL: PRICE_URL,
        },
    )
    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    assert await _revenue(hass, FIRST_HOUR, LAST_FULL_HOUR) == round(
        _hours(FIRST_HOUR, LAST_FULL_HOUR) * 2 * PRICE_NOVEMBER, 4
    )


async def test_missing_meter_creates_issue(
    recorder_mock: None,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_price_page: None,
    issue_registry: ir.IssueRegistry,
) -> None:
    """A meter without statistics fails the update with a repair issue."""
    freezer.move_to(NOW)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_EXPORT_STATISTIC: "sensor.gone"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.runtime_data.last_update_success is False
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_METER_MISSING) is not None
    state = hass.states.get(MARKET_PRICE)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_METER_MISSING) is None


async def test_price_missing_issue(
    recorder_mock: None,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    mock_price_page: None,
    issue_registry: ir.IssueRegistry,
) -> None:
    """The price of the previous month still missing on the 20th is reported."""
    freezer.move_to(datetime(2027, 1, 20, 9, tzinfo=UTC))
    await async_add_feed_in(hass, LAST_FULL_HOUR)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    issue = issue_registry.async_get_issue(DOMAIN, ISSUE_PRICE_MISSING)
    assert issue is not None
    assert issue.translation_placeholders["month"] == "2026-12"


async def test_failed_recalculation_is_kept(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A failed recalculation is reported and done again on the next run."""
    coordinator = setup_integration.runtime_data
    with (
        patch.object(coordinator, "_async_recalculate", side_effect=RuntimeError("db")),
        pytest.raises(HomeAssistantError),
    ):
        await hass.services.async_call(
            DOMAIN, OemagService.RECALCULATE, {}, blocking=True
        )
    assert coordinator._recalculate_all is True

    with patch.object(coordinator, "_async_recalculate") as recalculate:
        await coordinator.async_scheduled_refresh(NOW)
    recalculate.assert_called_once_with(None)
    assert coordinator._recalculate_all is False


async def test_reload_does_not_download_again(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Saving the options shortly after a download does not download again."""
    assert aioclient_mock.call_count == 1

    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()

    assert aioclient_mock.call_count == 1


async def test_undecodable_page(
    recorder_mock: None,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A page that is no UTF-8 text counts as a failed download."""
    aioclient_mock.get(
        PRICE_URL,
        content=b"\xff\xfe\xfa",
        headers={"Content-Type": "text/html; charset=utf-8"},
    )
    freezer.move_to(NOW)
    await async_add_feed_in(hass, LAST_FULL_HOUR)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = mock_config_entry.runtime_data
    assert coordinator.last_update_success is True
    assert coordinator.fetch_failures == 1


async def test_market_price_ignores_own_future_price(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """An own price for a future month is not shown as market price."""
    await hass.services.async_call(
        DOMAIN,
        OemagService.SET_PRICE,
        {OemagServiceArgument.MONTH: "2027-05", OemagServiceArgument.PRICE: 20.0},
        blocking=True,
    )

    state = hass.states.get(MARKET_PRICE)
    assert state is not None
    assert state.state == "14.874"
    assert state.attributes["month"] == "2026-11"


async def test_diagnostics(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Diagnostics contain settings, prices and the last data."""
    result = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert result["config"] == {CONF_EXPORT_STATISTIC: "sensor.grid_export_total"}
    assert result["prices"]["2026-11"]["ct_per_kwh"] == 14.874
    assert result["data"]["latest_month"] == "2026-11"
    assert result["fetch_failures"] == 0


@pytest.mark.parametrize(
    ("price", "provisional", "status"),
    [
        (MonthPrice(14.874, None, SOURCE_WEB), True, "provisional"),
        (MonthPrice(14.874, None, SOURCE_WEB), False, "final"),
        (MonthPrice(15.0, None, SOURCE_MANUAL), False, "own"),
        (MonthPrice(15.0, None, SOURCE_MANUAL), True, "provisional"),
        (None, True, "provisional"),
    ],
)
def test_price_status(price: MonthPrice | None, provisional: bool, status: str) -> None:
    """The status says whether a price is provisional, final or set by the user."""
    assert _price_status(price, provisional) == status


async def test_status_attribute(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The current month is provisional until an own price is set."""
    state = hass.states.get("sensor.oemag_current_price")
    assert state is not None
    assert state.attributes["status"] == "provisional"

    await hass.services.async_call(
        DOMAIN,
        OemagService.SET_PRICE,
        {OemagServiceArgument.MONTH: "2026-12", OemagServiceArgument.PRICE: 10.0},
        blocking=True,
    )

    state = hass.states.get("sensor.oemag_current_price")
    assert state.attributes["status"] == "own"


async def test_fetch_listener_runs_only_when_due(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The listener at the own fetch minute updates only when a download is due."""
    coordinator = setup_integration.runtime_data
    calculated = coordinator.data.last_calculation

    later = NOW + timedelta(hours=2)
    freezer.move_to(later)
    await coordinator.async_scheduled_fetch(later)
    assert coordinator.data.last_calculation == calculated
    assert aioclient_mock.call_count == 1

    night = dt_util.as_utc(
        datetime.combine(date(2026, 12, 13), coordinator.fetch_time, VIENNA)
    )
    freezer.move_to(night)
    await coordinator.async_scheduled_fetch(night)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 2


async def test_failed_download_keeps_previous_month(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Only a successful download recalculates the previous month."""
    coordinator = setup_integration.runtime_data
    night = dt_util.as_utc(
        datetime.combine(date(2026, 12, 13), coordinator.fetch_time, VIENNA)
    )
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRICE_URL, exc=aiohttp.ClientError)
    freezer.move_to(night)

    with patch.object(coordinator, "_async_recalculate") as recalculate:
        await coordinator.async_scheduled_refresh(night)

    start = recalculate.call_args.args[0]
    assert start is not None
    assert start > datetime(2026, 12, 12, tzinfo=UTC)


async def test_reload_later_downloads_again(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A reload more than an hour after the last download downloads again."""
    freezer.move_to(NOW + timedelta(hours=2))
    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()

    assert aioclient_mock.call_count == 2


async def test_failed_recalculation_from_date_is_kept(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A failed recalculation from a day stays requested; set_price reports it."""
    coordinator = setup_integration.runtime_data
    with (
        patch.object(coordinator, "_async_recalculate", side_effect=RuntimeError("db")),
        pytest.raises(HomeAssistantError) as error,
    ):
        await hass.services.async_call(
            DOMAIN,
            OemagService.RECALCULATE,
            {OemagServiceArgument.FROM_DATE: "2026-11-01"},
            blocking=True,
        )
    assert error.value.translation_key == "calculation_failed"
    assert coordinator._recalculate_from == datetime(2026, 10, 31, 23, tzinfo=UTC)

    with (
        patch.object(coordinator, "_async_recalculate", side_effect=RuntimeError("db")),
        pytest.raises(HomeAssistantError),
    ):
        await hass.services.async_call(
            DOMAIN,
            OemagService.SET_PRICE,
            {OemagServiceArgument.MONTH: "2026-12", OemagServiceArgument.PRICE: 9.0},
            blocking=True,
        )


async def test_meter_issue_removed_when_fixed(
    recorder_mock: None,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_price_page: None,
    issue_registry: ir.IssueRegistry,
) -> None:
    """Selecting a meter with statistics removes the issue; actions name the cause."""
    freezer.move_to(NOW)
    await async_add_feed_in(hass, LAST_FULL_HOUR)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_EXPORT_STATISTIC: "sensor.gone"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_METER_MISSING) is not None

    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            DOMAIN, OemagService.RECALCULATE, {}, blocking=True
        )
    assert error.value.translation_key == "meter_missing"

    hass.config_entries.async_update_entry(
        entry, options={CONF_EXPORT_STATISTIC: "sensor.grid_export_total"}
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert issue_registry.async_get_issue(DOMAIN, ISSUE_METER_MISSING) is None
    assert entry.runtime_data.last_update_success is True


async def test_new_price_fires_event(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    price_page: str,
) -> None:
    """A newly published month fires one event with its recalculated revenue."""
    events = async_capture_events(hass, EVENT_PRICE_PUBLISHED)
    coordinator = setup_integration.runtime_data
    night = dt_util.as_utc(
        datetime.combine(date(2026, 12, 13), coordinator.fetch_time, VIENNA)
    )
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        PRICE_URL,
        text=price_page.replace(
            "</tbody>",
            "<tr><td>Dezember</td><td>10,000 ct/kWh</td><td>9,9 ct/kWh</td>"
            "<td></td><td>Day-Ahead</td></tr></tbody>",
        ),
    )

    freezer.move_to(night)
    await coordinator.async_scheduled_refresh(night)
    await hass.async_block_till_done()
    await coordinator.async_scheduled_refresh(night + timedelta(hours=1))
    await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data == {
        "month": "2026-12",
        "price": 10.0,
        "basis": "day_ahead",
        "revenue": round(_hours(DECEMBER, LAST_FULL_HOUR) * 0.1, 2),
    }


async def test_no_event_for_known_or_old_prices(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
) -> None:
    """Setup with built-in prices and long past months fire no event."""
    events = async_capture_events(hass, EVENT_PRICE_PUBLISHED)
    coordinator = setup_integration.runtime_data

    await coordinator.async_apply_downloaded_prices(
        {"2002-12": MonthPrice(3.0, None, SOURCE_WEB)}, date(2026, 12, 1)
    )
    await hass.async_block_till_done()

    assert events == []


async def test_new_builtin_prices_keep_manual_prices(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A release with a changed prices.json does not replace the user's prices."""
    await hass.services.async_call(
        DOMAIN,
        OemagService.SET_PRICE,
        {OemagServiceArgument.MONTH: "2026-11", OemagServiceArgument.PRICE: 12.0},
        blocking=True,
    )
    await async_wait_recording_done(hass)

    # The update replaces the built-in table, then Home Assistant restarts.
    coordinator = setup_integration.runtime_data
    builtin = dict(coordinator.base_prices)
    builtin["2026-11"] = MonthPrice(20.0, "cap", "built-in")
    with patch("custom_components.oemag.coordinator.BUILTIN_PRICES", builtin):
        await hass.config_entries.async_reload(setup_integration.entry_id)
        await hass.async_block_till_done()
        await async_wait_recording_done(hass)

        coordinator = setup_integration.runtime_data
        assert coordinator.prices["2026-11"] == MonthPrice(12.0, None, SOURCE_MANUAL)

    assert setup_integration.options["manual_prices"] == {"2026-11": 12.0}
    november = datetime(2026, 10, 31, 23, tzinfo=UTC)
    assert await _revenue(hass, november, DECEMBER) == round(
        _hours(november, DECEMBER) * 0.12, 4
    )
