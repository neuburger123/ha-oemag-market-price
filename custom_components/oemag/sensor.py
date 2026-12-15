"""Sensors of the OeMAG integration."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, PROJECT_URL, STATISTIC_UNIT
from .coordinator import OemagConfigEntry, OemagCoordinator, OemagData

PARALLEL_UPDATES = 0

PRICE_UNIT = "ct/kWh"


@dataclass(frozen=True, kw_only=True)
class OemagSensorDescription(SensorEntityDescription):
    """Describe an OeMAG sensor."""

    value_fn: Callable[[OemagData], float | datetime | None]
    attributes_fn: Callable[[OemagData], dict[str, Any]] | None = None


SENSORS: tuple[OemagSensorDescription, ...] = (
    OemagSensorDescription(
        key="market_price",
        translation_key="market_price",
        native_unit_of_measurement=PRICE_UNIT,
        suggested_display_precision=3,
        value_fn=lambda d: d.latest_price.ct_per_kwh if d.latest_price else None,
        attributes_fn=lambda d: {
            "month": d.latest_month,
            "basis": d.latest_price.basis if d.latest_price else None,
            "source": d.latest_price.source if d.latest_price else None,
        },
    ),
    OemagSensorDescription(
        key="current_price",
        translation_key="current_price",
        native_unit_of_measurement=PRICE_UNIT,
        suggested_display_precision=3,
        value_fn=lambda d: d.current_price.ct_per_kwh if d.current_price else None,
        attributes_fn=lambda d: {
            "month": d.current_month,
            "basis": d.current_price.basis if d.current_price else None,
            "provisional": d.current_provisional,
            "status": d.current_status,
        },
    ),
    OemagSensorDescription(
        key="revenue_this_month",
        translation_key="revenue_this_month",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=STATISTIC_UNIT,
        suggested_display_precision=2,
        value_fn=lambda d: d.revenue_this_month,
        attributes_fn=lambda d: {"provisional": d.current_provisional},
    ),
    OemagSensorDescription(
        key="revenue_last_month",
        translation_key="revenue_last_month",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=STATISTIC_UNIT,
        suggested_display_precision=2,
        value_fn=lambda d: d.revenue_last_month,
    ),
    OemagSensorDescription(
        key="revenue_this_year",
        translation_key="revenue_this_year",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=STATISTIC_UNIT,
        suggested_display_precision=2,
        value_fn=lambda d: d.revenue_this_year,
    ),
    OemagSensorDescription(
        key="revenue_total",
        translation_key="revenue_total",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=STATISTIC_UNIT,
        suggested_display_precision=2,
        value_fn=lambda d: d.revenue_total,
        attributes_fn=lambda d: {"provisional": d.current_provisional},
    ),
    OemagSensorDescription(
        key="last_price_fetch",
        translation_key="last_price_fetch",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.last_fetch,
    ),
    OemagSensorDescription(
        key="last_calculation",
        translation_key="last_calculation",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda d: d.last_calculation,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OemagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(OemagSensor(coordinator, description) for description in SENSORS)


class OemagSensor(CoordinatorEntity[OemagCoordinator], SensorEntity):
    """An OeMAG sensor."""

    _attr_has_entity_name = True
    entity_description: OemagSensorDescription

    def __init__(
        self, coordinator: OemagCoordinator, description: OemagSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{description.key}"
        # Same entity ID in every language; the name shown is translated.
        self.entity_id = f"sensor.{DOMAIN}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="OeMAG",
            manufacturer="neuburger123",
            model="Feed-in revenue (unofficial)",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=PROJECT_URL,
        )

    @property
    def available(self) -> bool:
        """Return False until the first calculation has finished."""
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self) -> float | datetime | None:
        """Return the value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes."""
        if (attributes_fn := self.entity_description.attributes_fn) is None:
            return None
        return attributes_fn(self.coordinator.data)
