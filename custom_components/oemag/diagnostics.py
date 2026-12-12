"""Diagnostics for the OeMAG integration."""

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import OemagConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: OemagConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    return {
        "config": {**entry.data, **entry.options},
        "fetch_failures": coordinator.fetch_failures,
        "fetch_time": coordinator.fetch_time.isoformat(),
        "prices": {
            key: asdict(price) for key, price in sorted(coordinator.prices.items())
        },
        "manual_prices": sorted(coordinator.manual_prices),
        "data": asdict(coordinator.data) if coordinator.data else None,
    }
