"""Actions of the OeMAG integration."""

import probatio

from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.update_coordinator import UpdateFailed

from .const import DOMAIN, OemagService, OemagServiceArgument
from .coordinator import OemagConfigEntry
from .prices import is_month_key

RECALCULATE_SCHEMA = probatio.Schema(
    {probatio.Optional(OemagServiceArgument.FROM_DATE): cv.date}
)


def _month(value: str) -> str:
    value = cv.string(value)
    if not is_month_key(value):
        raise probatio.Invalid("expected YYYY-MM")
    return value


SET_PRICE_SCHEMA = probatio.Schema(
    {
        probatio.Required(OemagServiceArgument.MONTH): _month,
        probatio.Optional(OemagServiceArgument.PRICE): probatio.All(
            probatio.Coerce(float), probatio.Range(min=0, max=100)
        ),
    }
)


def _loaded_entry(hass: HomeAssistant) -> OemagConfigEntry:
    entries: list[OemagConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_loaded"
        )
    return entries[0]


def _raise_if_failed(entry: OemagConfigEntry) -> None:
    coordinator = entry.runtime_data
    if coordinator.last_update_success:
        return
    error = coordinator.last_exception
    if isinstance(error, UpdateFailed) and error.translation_key:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=error.translation_key,
            translation_placeholders=error.translation_placeholders,
        )
    raise HomeAssistantError(
        translation_domain=DOMAIN, translation_key="calculation_failed"
    )


async def _async_recalculate(call: ServiceCall) -> None:
    entry = _loaded_entry(call.hass)
    await entry.runtime_data.async_request_recalculation(
        call.data.get(OemagServiceArgument.FROM_DATE)
    )
    _raise_if_failed(entry)


async def _async_set_price(call: ServiceCall) -> None:
    entry = _loaded_entry(call.hass)
    await entry.runtime_data.async_set_manual_price(
        call.data[OemagServiceArgument.MONTH],
        call.data.get(OemagServiceArgument.PRICE),
    )
    _raise_if_failed(entry)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    async_register_admin_service(
        hass, DOMAIN, OemagService.RECALCULATE, _async_recalculate, RECALCULATE_SCHEMA
    )
    async_register_admin_service(
        hass, DOMAIN, OemagService.SET_PRICE, _async_set_price, SET_PRICE_SCHEMA
    )
