"""Config flow for the OeMAG integration."""

from dataclasses import dataclass
from datetime import date, timedelta
from functools import partial
from typing import Any

import aiohttp
import probatio

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import get_metadata
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    DateSelector,
    EntitySelector,
    EntitySelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_EXPORT_STATISTIC,
    CONF_MANUAL_PRICES,
    CONF_PRICE_URL,
    DOMAIN,
    PRICE_URL,
    RUN_MINUTE,
)
from .coordinator import OemagConfigEntry
from .prices import (
    EARLIEST_MONTH,
    SOURCE_MANUAL,
    MonthPrice,
    PriceParseError,
    changed_months,
    merge_prices,
    month_key,
    resolve_price,
)

CONF_FROM_DATE = "from_date"

_EXPORT_HINTS = ("export", "einspeis", "feed", "return", "grid_out")
_PERIOD_WORDS = ("today", "daily", "heute", "month", "monat", "year", "jahr")


def _export_selector() -> EntitySelector:
    return EntitySelector(
        EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.ENERGY)
    )


def _suggest_export_sensor(hass: HomeAssistant) -> str | None:
    """Return the energy meter that most looks like the total grid feed-in."""
    candidates: list[tuple[int, str]] = []
    for state in hass.states.async_all("sensor"):
        attributes = state.attributes
        if attributes.get("device_class") != SensorDeviceClass.ENERGY:
            continue
        if attributes.get("state_class") not in (
            SensorStateClass.TOTAL,
            SensorStateClass.TOTAL_INCREASING,
        ):
            continue
        entity_id = state.entity_id
        if not any(hint in entity_id for hint in _EXPORT_HINTS):
            continue
        score = 2 if "total" in entity_id else 0
        if any(word in entity_id for word in _PERIOD_WORDS):
            score -= 3
        candidates.append((score, entity_id))
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item[0], item[1]))[1]


async def _async_validate_export(hass: HomeAssistant, statistic_id: str) -> str | None:
    """Return an error key when the sensor has no usable energy statistic."""
    metadata = await get_instance(hass).async_add_executor_job(
        partial(get_metadata, hass, statistic_ids={statistic_id})
    )
    if statistic_id not in metadata:
        return "statistic_not_found"
    meta = metadata[statistic_id][1]
    if not meta["has_sum"] or meta.get("unit_class") != "energy":
        return "not_energy_statistic"
    return None


def _change_table(old: dict[str, MonthPrice], new: dict[str, MonthPrice]) -> str:
    """Return changed months as Markdown table rows."""

    def value(table: dict[str, MonthPrice], key: str) -> str:
        return f"{table[key].ct_per_kwh:.3f}" if key in table else "-"

    return "\n".join(
        f"| {key} | {value(old, key)} | {value(new, key)} |"
        for key in sorted(changed_months(old, new))
    )


@dataclass(frozen=True, slots=True)
class _PriceField:
    """One field of the price table: a month or, before 2024, a quarter."""

    key: str
    months: tuple[str, ...]
    shown: float | None


_PRICE_SELECTOR = TextSelector(TextSelectorConfig(suffix="ct/kWh"))
_FIRST_MONTHLY_YEAR = 2024


def _format_price(value: float | None) -> str:
    """Return a price as text with a decimal point, like number fields in HA."""
    return "" if value is None else f"{value:.3f}"


def _parse_price(text: str | None) -> float | None:
    """Return the price entered in a field; empty means no price.

    Raises ValueError for text that is no price between 0 and 100 ct/kWh.
    """
    if text is None or not str(text).strip():
        return None
    value = round(float(str(text).strip().replace(",", ".")), 3)
    if not 0 <= value <= 100:
        raise ValueError(text)
    return value


def _price_table_fields(
    prices: dict[str, MonthPrice], today: date
) -> dict[str, list[_PriceField]]:
    """Return the price table fields by year, newest year and month first."""
    table: dict[str, list[_PriceField]] = {}
    for year in range(today.year, int(EARLIEST_MONTH[:4]) - 1, -1):
        if year < _FIRST_MONTHLY_YEAR:
            groups = [
                (
                    f"{year}-Q{q}",
                    tuple(month_key(year, m) for m in range(q * 3 - 2, q * 3 + 1)),
                )
                for q in range(4, 0, -1)
            ]
        else:
            last = today.month if year == today.year else 12
            groups = [
                (month_key(year, m), (month_key(year, m),)) for m in range(last, 0, -1)
            ]
        fields = []
        for key, months in groups:
            price, _provisional = resolve_price(prices, months[0])
            shown = None if price is None else round(price.ct_per_kwh, 3)
            fields.append(_PriceField(key, months, shown))
        table[str(year)] = fields
    return table


def _parse_price_table(
    table: dict[str, list[_PriceField]], user_input: dict[str, Any]
) -> tuple[dict[str, dict[str, float | None]], list[str]]:
    """Return the entered prices of the submitted sections and invalid fields."""
    parsed: dict[str, dict[str, float | None]] = {}
    invalid: list[str] = []
    for year, values in user_input.items():
        parsed[year] = {}
        for field in table.get(year, []):
            try:
                parsed[year][field.key] = _parse_price(values.get(field.key))
            except ValueError:
                invalid.append(field.key)
    return parsed, invalid


def _apply_price_table(
    manual: dict[str, float],
    base: dict[str, MonthPrice],
    table: dict[str, list[_PriceField]],
    parsed: dict[str, dict[str, float | None]],
) -> dict[str, float]:
    """Return the own prices after the price table was saved.

    An unchanged value keeps its state, an empty field removes the own price
    and a value equal to the built-in or downloaded price is not stored.
    """
    for year, values in parsed.items():
        for field in table.get(year, []):
            value = values.get(field.key)
            if value is None:
                for month in field.months:
                    manual.pop(month, None)
                continue
            if value == field.shown:
                continue
            # Only a real built-in or downloaded price counts, not a provisional one.
            base_values = {
                round(base[month].ct_per_kwh, 3) if month in base else None
                for month in field.months
            }
            for month in field.months:
                if base_values == {value}:
                    manual.pop(month, None)
                else:
                    manual[month] = value
    return manual


def _price_change_table(
    table: dict[str, list[_PriceField]],
    old_manual: dict[str, float],
    new_manual: dict[str, float],
    base: dict[str, MonthPrice],
) -> str:
    """Return the changed fields as Markdown table rows (✎ marks own prices).

    Provisional months are listed too when their price changes with them, and
    a quarter is listed when any of its months changes.
    """

    def effective(manual: dict[str, float]) -> dict[str, MonthPrice]:
        return merge_prices(
            base,
            {
                key: MonthPrice(value, None, SOURCE_MANUAL)
                for key, value in manual.items()
            },
        )

    def value(prices: dict[str, MonthPrice], month: str) -> float | None:
        price = resolve_price(prices, month)[0]
        return None if price is None else round(price.ct_per_kwh, 3)

    old_prices, new_prices = effective(old_manual), effective(new_manual)
    rows = []
    for fields in table.values():
        for field in fields:
            if all(
                value(old_prices, month) == value(new_prices, month)
                and (month in old_manual) == (month in new_manual)
                for month in field.months
            ):
                continue
            new = value(new_prices, field.months[0])
            mark = " ✎" if any(month in new_manual for month in field.months) else ""
            old_text = _format_price(field.shown) or "-"
            new_text = _format_price(new) or "-"
            rows.append(f"| {field.key} | {old_text} | {new_text}{mark} |")
    return "\n".join(rows)


class OemagConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up the OeMAG feed-in revenue."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the feed-in meter."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := await _async_validate_export(
                self.hass, user_input[CONF_EXPORT_STATISTIC]
            ):
                errors[CONF_EXPORT_STATISTIC] = error
            else:
                title = (
                    "Marktpreis PV"
                    if self.hass.config.language.startswith("de")
                    else "PV market price"
                )
                return self.async_create_entry(title=title, data=user_input)

        suggested = user_input or {
            CONF_EXPORT_STATISTIC: _suggest_export_sensor(self.hass)
        }
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(
                    {probatio.Required(CONF_EXPORT_STATISTIC): _export_selector()}
                ),
                suggested,
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: OemagConfigEntry) -> OemagOptionsFlow:
        """Return the options flow."""
        return OemagOptionsFlow()


class OemagOptionsFlow(OptionsFlowWithReload):
    """Settings, price table and price download."""

    config_entry: OemagConfigEntry

    def __init__(self) -> None:
        """Initialize the options flow."""
        self._downloaded: dict[str, MonthPrice] = {}
        self._table: dict[str, list[_PriceField]] = {}
        self._entered: dict[str, Any] = {}
        self._new_manual: dict[str, float] = {}
        self._changes = ""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the menu."""
        return self.async_show_menu(
            step_id="init", menu_options=["settings", "prices", "download", "help"]
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the feed-in meter and the price page."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := await _async_validate_export(
                self.hass, user_input[CONF_EXPORT_STATISTIC]
            ):
                errors[CONF_EXPORT_STATISTIC] = error
            if not user_input[CONF_PRICE_URL].startswith(("http://", "https://")):
                errors[CONF_PRICE_URL] = "invalid_url"
            if not errors:
                return self.async_create_entry(
                    data={**self.config_entry.options, **user_input}
                )

        coordinator = self.config_entry.runtime_data
        current = {
            CONF_EXPORT_STATISTIC: coordinator.export_statistic,
            CONF_PRICE_URL: coordinator.price_url,
        }
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(
                    {
                        probatio.Required(CONF_EXPORT_STATISTIC): _export_selector(),
                        probatio.Required(CONF_PRICE_URL): TextSelector(
                            TextSelectorConfig(type=TextSelectorType.URL)
                        ),
                    }
                ),
                user_input or current,
            ),
            errors=errors,
            description_placeholders={"default_url": PRICE_URL},
        )

    async def async_step_prices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show all prices by year; changed values are confirmed and saved."""
        coordinator = self.config_entry.runtime_data
        if user_input is None:
            self._table = _price_table_fields(coordinator.prices, dt_util.now().date())
            return self._show_price_table(None)

        parsed, invalid = _parse_price_table(self._table, user_input)
        if invalid:
            return self._show_price_table(user_input, invalid)
        old_manual = dict(self.config_entry.options.get(CONF_MANUAL_PRICES, {}))
        new_manual = _apply_price_table(
            dict(old_manual), coordinator.base_prices, self._table, parsed
        )
        if new_manual == old_manual:
            return self.async_abort(reason="no_changes")
        self._entered = user_input
        self._new_manual = new_manual
        self._changes = _price_change_table(
            self._table,
            old_manual,
            new_manual,
            coordinator.base_prices,
        )
        return await self.async_step_prices_confirm()

    async def async_step_prices_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the changes before they are saved."""
        return self.async_show_menu(
            step_id="prices_confirm",
            menu_options=["prices_save", "prices_edit"],
            description_placeholders={"changes": self._changes},
        )

    async def async_step_prices_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the confirmed own prices."""
        return self.async_create_entry(
            data={**self.config_entry.options, CONF_MANUAL_PRICES: self._new_manual}
        )

    async def async_step_prices_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Go back to the price table with the entered values."""
        return self._show_price_table(self._entered)

    def _show_price_table(
        self, entered: dict[str, Any] | None, invalid: list[str] | None = None
    ) -> ConfigFlowResult:
        schema: dict[Any, Any] = {}
        current_year = str(dt_util.now().year)
        for year, fields in self._table.items():
            # A year missing from the entered values keeps its prices as shown.
            values = None if entered is None else entered.get(year)
            schema[probatio.Optional(year)] = section(
                probatio.Schema(
                    {
                        probatio.Optional(
                            field.key,
                            description={
                                "suggested_value": values.get(field.key, "")
                                if values is not None
                                else _format_price(field.shown)
                            },
                        ): _PRICE_SELECTOR
                        for field in fields
                    }
                ),
                {
                    "collapsed": year != current_year
                    and not (invalid and any(f.key in invalid for f in fields))
                },
            )
        manual = sorted(self.config_entry.runtime_data.manual_prices)
        return self.async_show_form(
            step_id="prices",
            data_schema=probatio.Schema(schema),
            errors={"base": "invalid_price"} if invalid else None,
            description_placeholders={
                "manual": ", ".join(manual) or "-",
                "fields": ", ".join(invalid or []),
            },
        )

    async def async_step_download(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Download the prices and show what would change."""
        coordinator = self.config_entry.runtime_data
        if not self._downloaded:
            try:
                self._downloaded = await coordinator.async_download_prices()
            except TimeoutError, aiohttp.ClientError:
                return self.async_abort(
                    reason="cannot_connect",
                    description_placeholders={"url": coordinator.price_url},
                )
            except PriceParseError:
                return self.async_abort(
                    reason="no_price_table",
                    description_placeholders={"url": coordinator.price_url},
                )

        old = coordinator.prices
        new = merge_prices(old, self._downloaded, coordinator.manual_prices)
        if user_input is not None:
            self.config_entry.async_create_background_task(
                self.hass,
                coordinator.async_apply_downloaded_prices(
                    self._downloaded, date.fromisoformat(user_input[CONF_FROM_DATE])
                ),
                "oemag_apply_downloaded_prices",
            )
            return self.async_create_entry(data=dict(self.config_entry.options))

        changed = changed_months(old, new)
        today = dt_util.now().date()
        default_from = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        if changed:
            default_from = min(default_from, date.fromisoformat(f"{min(changed)}-01"))
        return self.async_show_form(
            step_id="download",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_FROM_DATE, default=default_from.isoformat()
                    ): DateSelector()
                }
            ),
            description_placeholders={
                "url": coordinator.price_url,
                "earliest": f"{EARLIEST_MONTH}-01",
                "count": str(len(self._downloaded)),
                "changes": _change_table(old, new) or "| - | - | - |",
            },
        )

    async def async_step_help(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain how the integration works."""
        if user_input is not None:
            return await self.async_step_init()
        return self.async_show_form(
            step_id="help",
            data_schema=probatio.Schema({}),
            description_placeholders={
                "earliest": f"{EARLIEST_MONTH}-01",
                "minute": f"{RUN_MINUTE:02d}",
            },
        )
