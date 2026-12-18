"""OeMAG feed-in revenue for Home Assistant."""

from datetime import tzinfo

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    ISSUE_FETCH_FAILED,
    ISSUE_METER_MISSING,
    ISSUE_PRICE_MISSING,
    PRICE_TIMEZONE,
    RUN_MINUTE,
)
from .coordinator import OemagConfigEntry, OemagCoordinator
from .services import async_setup_services

PLATFORMS: list[Platform] = [Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the actions of the integration."""
    async_setup_services(hass)
    return True


async def _async_price_time_zone() -> tzinfo:
    """Return the time zone of the OeMAG prices without blocking the loop."""
    tz = await dt_util.async_get_time_zone(PRICE_TIMEZONE)
    if tz is None:
        raise RuntimeError(f"Time zone {PRICE_TIMEZONE} is not available")
    return tz


async def async_setup_entry(hass: HomeAssistant, entry: OemagConfigEntry) -> bool:
    """Set up OeMAG from a config entry."""
    coordinator = OemagCoordinator(hass, entry, await _async_price_time_zone())
    await coordinator.async_load()
    entry.runtime_data = coordinator

    # The recorder commits only once Home Assistant runs, so the first
    # calculation must not block the start.
    entry.async_on_unload(async_at_started(hass, coordinator.async_first_refresh))
    # Checked every hour at the own minute and second, so each installation
    # downloads at its own time; the fetch time itself is Vienna local time.
    fetch_time = coordinator.fetch_time
    entry.async_on_unload(
        async_track_time_change(
            hass,
            coordinator.async_scheduled_fetch,
            minute=fetch_time.minute,
            second=fetch_time.second,
        )
    )
    entry.async_on_unload(
        async_track_time_change(
            hass,
            coordinator.async_scheduled_refresh,
            minute=RUN_MINUTE,
            second=0,
        )
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: OemagConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: OemagConfigEntry) -> None:
    """Remove the revenue statistic, stored prices and repair issues."""
    coordinator = OemagCoordinator(hass, entry, await _async_price_time_zone())
    await coordinator.async_remove_data()
    for issue in (ISSUE_FETCH_FAILED, ISSUE_METER_MISSING, ISSUE_PRICE_MISSING):
        ir.async_delete_issue(hass, DOMAIN, issue)
