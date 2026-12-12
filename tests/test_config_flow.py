"""Tests for the OeMAG config and options flows."""

from datetime import UTC, datetime
from typing import Any

import aiohttp
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.oemag.config_flow import _format_price
from custom_components.oemag.const import (
    CONF_EXPORT_STATISTIC,
    CONF_MANUAL_PRICES,
    CONF_PRICE_URL,
    DOMAIN,
    PRICE_URL,
)
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .common import async_add_feed_in
from .conftest import EXPORT_STATISTIC

NOW = datetime(2026, 12, 12, 9, 20, tzinfo=UTC)


@pytest.fixture(autouse=True)
async def feed_in(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Provide a feed-in statistic."""
    freezer.move_to(NOW)
    await async_add_feed_in(hass, datetime(2026, 10, 2, tzinfo=UTC))


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_price_page: None
) -> MockConfigEntry:
    """Set up the integration."""
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


@pytest.mark.usefixtures("mock_setup_entry")
async def test_user_flow(hass: HomeAssistant) -> None:
    """A recorded energy sensor creates the entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EXPORT_STATISTIC: EXPORT_STATISTIC}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "PV market price"
    assert result["data"] == {CONF_EXPORT_STATISTIC: EXPORT_STATISTIC}


@pytest.mark.usefixtures("mock_setup_entry")
async def test_user_flow_suggests_export_sensor(hass: HomeAssistant) -> None:
    """An energy sensor named like a feed-in meter is suggested."""
    for entity_id in (
        "sensor.meter_1_export_today",
        "sensor.inverter_grid_export_total",
        "sensor.house_consumption_total",
    ):
        hass.states.async_set(
            entity_id,
            "100",
            {"device_class": "energy", "state_class": "total_increasing"},
        )
    hass.states.async_set("sensor.export_power", "5", {"device_class": "power"})
    hass.states.async_set(
        "sensor.export_energy_measurement",
        "5",
        {"device_class": "energy", "state_class": "measurement"},
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    field = next(iter(result["data_schema"].schema))
    assert field.description == {"suggested_value": "sensor.inverter_grid_export_total"}


@pytest.mark.usefixtures("mock_setup_entry")
async def test_user_flow_suggests_nothing(hass: HomeAssistant) -> None:
    """Without a matching energy sensor no meter is suggested."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    field = next(iter(result["data_schema"].schema))
    assert field.description == {"suggested_value": None}


@pytest.mark.usefixtures("mock_setup_entry")
async def test_user_flow_not_energy_statistic(hass: HomeAssistant) -> None:
    """A statistic without an energy sum shows an error and the flow can recover."""
    async_import_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.ARITHMETIC,
            has_sum=False,
            name="Temperature",
            source="recorder",
            statistic_id="sensor.temperature",
            unit_class="temperature",
            unit_of_measurement="°C",
        ),
        [StatisticData(start=datetime(2026, 10, 1, tzinfo=UTC), mean=5.0)],
    )
    await async_wait_recording_done(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EXPORT_STATISTIC: "sensor.temperature"}
    )
    assert result["errors"] == {CONF_EXPORT_STATISTIC: "not_energy_statistic"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EXPORT_STATISTIC: EXPORT_STATISTIC}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("mock_setup_entry")
async def test_user_flow_unknown_statistic(hass: HomeAssistant) -> None:
    """A sensor without statistics shows an error and the flow can recover."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EXPORT_STATISTIC: "sensor.unknown"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_EXPORT_STATISTIC: "statistic_not_found"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EXPORT_STATISTIC: EXPORT_STATISTIC}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_single_instance(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Only one entry is allowed."""
    mock_config_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_options_settings(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Meter and price page can be changed."""
    aioclient_mock.get("https://example.com/preise", exc=aiohttp.ClientError)
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["type"] is FlowResultType.MENU

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_EXPORT_STATISTIC: "sensor.unknown", CONF_PRICE_URL: "ftp://x"},
    )
    assert result["errors"] == {
        CONF_EXPORT_STATISTIC: "statistic_not_found",
        CONF_PRICE_URL: "invalid_url",
    }

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_EXPORT_STATISTIC: EXPORT_STATISTIC,
            CONF_PRICE_URL: "https://example.com/preise",
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options[CONF_PRICE_URL] == "https://example.com/preise"
    assert loaded_entry.runtime_data.price_url == "https://example.com/preise"


def _form_values(result: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Return what the frontend submits for an untouched price table."""
    values: dict[str, dict[str, str]] = {}
    for year_marker, year_section in result["data_schema"].schema.items():
        values[str(year_marker)] = {
            str(field): field.description["suggested_value"]
            for field in year_section.schema.schema
            if field.description["suggested_value"]
        }
    return values


async def _open_prices(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "prices"}
    )


async def test_options_price_table(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """All prices are shown by year, newest first; only the current year is open."""
    result = await _open_prices(hass, loaded_entry)

    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["manual"] == "-"
    sections = {str(k): v for k, v in result["data_schema"].schema.items()}
    assert next(iter(sections)) == "2026"
    assert list(sections)[-1] == "2003"
    assert sections["2026"].options == {"collapsed": False}
    assert sections["2025"].options == {"collapsed": True}
    values = _form_values(result)
    assert list(values["2026"]) == [f"2026-{m:02d}" for m in range(12, 0, -1)]
    assert values["2026"]["2026-12"] == "14.874"
    assert values["2023"] == {
        "2023-Q4": "12.464",
        "2023-Q3": "13.691",
        "2023-Q2": "14.457",
        "2023-Q1": "26.863",
    }


async def test_options_price_table_save(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """Changes are shown for confirmation and saved as own prices."""
    result = await _open_prices(hass, loaded_entry)
    values = _form_values(result)
    values["2026"]["2026-11"] = "15,0"
    values["2025"]["2025-01"] = "9.73"
    values["2023"]["2023-Q4"] = " 12.5 "

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )

    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "prices_confirm"
    assert result["description_placeholders"]["changes"] == (
        "| 2026-12 | 14.874 | 15.000 |\n"
        "| 2026-11 | 14.874 | 15.000 ✎ |\n"
        "| 2023-Q4 | 12.464 | 12.500 ✎ |"
    )
    assert CONF_MANUAL_PRICES not in loaded_entry.options

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "prices_save"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options[CONF_MANUAL_PRICES] == {
        "2026-11": 15.0,
        "2023-10": 12.5,
        "2023-11": 12.5,
        "2023-12": 12.5,
    }

    result = await _open_prices(hass, loaded_entry)
    assert result["description_placeholders"]["manual"] == (
        "2023-10, 2023-11, 2023-12, 2026-11"
    )
    values = _form_values(result)
    assert values["2026"]["2026-12"] == "15.000"
    values["2026"]["2026-11"] = ""
    values["2023"]["2023-Q4"] = "12,464"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )
    assert result["description_placeholders"]["changes"] == (
        "| 2026-12 | 15.000 | 14.874 |\n"
        "| 2026-11 | 15.000 | 14.874 |\n"
        "| 2023-Q4 | 12.500 | 12.464 |"
    )
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "prices_save"}
    )
    await hass.async_block_till_done()

    assert loaded_entry.options[CONF_MANUAL_PRICES] == {}


async def test_options_price_table_no_changes(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """Saving an untouched table changes nothing, also not the provisional month."""
    result = await _open_prices(hass, loaded_entry)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _form_values(result)
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_changes"
    assert CONF_MANUAL_PRICES not in loaded_entry.options


async def test_options_price_table_invalid_and_back(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """Invalid input is reported; from the confirmation one can go back."""
    result = await _open_prices(hass, loaded_entry)
    values = _form_values(result)
    values["2024"]["2024-05"] = "abc"
    values["2003"]["2003-Q1"] = "120"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_price"}
    assert result["description_placeholders"]["fields"] == "2024-05, 2003-Q1"
    sections = {str(k): v for k, v in result["data_schema"].schema.items()}
    assert sections["2024"].options == {"collapsed": False}

    values["2024"]["2024-05"] = "4,7"
    values["2003"]["2003-Q1"] = "2.45"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )
    assert result["step_id"] == "prices_confirm"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "prices_edit"}
    )
    assert result["step_id"] == "prices"
    assert _form_values(result)["2024"]["2024-05"] == "4,7"


async def test_options_download(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Downloaded prices are compared and applied from the chosen day."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        PRICE_URL,
        text="<p>Marktpreise 2026</p><table><tr><th>Monat</th>"
        "<th>Marktpreis Photovoltaik</th></tr>"
        "<tr><td>Oktober</td><td>10,000 ct/kWh</td></tr>"
        "<tr><td>Dezember</td><td>9,000 ct/kWh</td></tr></table>",
    )
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "download"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["count"] == "2"
    assert result["description_placeholders"]["changes"] == (
        "| 2026-10 | 14.874 | 10.000 |\n| 2026-12 | - | 9.000 |"
    )

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"from_date": "2026-10-01"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    prices = loaded_entry.runtime_data.prices
    assert prices["2026-10"].ct_per_kwh == 10.0
    assert prices["2026-12"].ct_per_kwh == 9.0


async def test_options_download_fails(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A page without a price table aborts the download."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRICE_URL, text="<html>Wartung</html>")
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "download"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_price_table"


async def test_options_help(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    """The help page returns to the menu without changing anything."""
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "help"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "help"
    assert result["description_placeholders"]["minute"] == "07"

    result = await hass.config_entries.options.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.MENU
    assert loaded_entry.options == {}


async def test_options_download_cannot_connect(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """An unreachable price page aborts the download."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRICE_URL, exc=aiohttp.ClientError)
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "download"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_options_price_table_provisional_month(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """A price for a provisional month is stored even if it equals an earlier price."""
    hass.config_entries.async_update_entry(
        loaded_entry, options={CONF_MANUAL_PRICES: {"2026-11": 15.0}}
    )
    result = await _open_prices(hass, loaded_entry)
    values = _form_values(result)
    assert values["2026"]["2026-12"] == "15.000"
    values["2026"]["2026-12"] = "14.874"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )
    assert result["step_id"] == "prices_confirm"
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "prices_save"}
    )
    await hass.async_block_till_done()

    assert loaded_entry.options[CONF_MANUAL_PRICES] == {
        "2026-11": 15.0,
        "2026-12": 14.874,
    }


async def test_options_price_table_missing_year(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """Own prices of a year that is not submitted stay as they are."""
    hass.config_entries.async_update_entry(
        loaded_entry, options={CONF_MANUAL_PRICES: {"2023-12": 12.5}}
    )
    result = await _open_prices(hass, loaded_entry)
    values = {"2026": _form_values(result)["2026"]}
    values["2026"]["2026-11"] = "15"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "prices_edit"}
    )
    assert _form_values(result)["2023"]["2023-Q4"] == "12.464"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "prices_save"}
    )
    await hass.async_block_till_done()

    assert loaded_entry.options[CONF_MANUAL_PRICES] == {
        "2023-12": 12.5,
        "2026-11": 15.0,
    }


def test_format_price() -> None:
    """A missing price is shown as an empty field, others with a decimal point."""
    assert _format_price(None) == ""
    assert _format_price(8.842) == "8.842"


async def test_options_price_table_quarter_month(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """An own price of one month inside a quarter shows up when it changes."""
    hass.config_entries.async_update_entry(
        loaded_entry, options={CONF_MANUAL_PRICES: {"2023-12": 12.5}}
    )
    result = await _open_prices(hass, loaded_entry)
    values = _form_values(result)
    assert values["2023"]["2023-Q4"] == "12.464"
    values["2023"]["2023-Q4"] = ""

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )

    assert result["step_id"] == "prices_confirm"
    assert result["description_placeholders"]["changes"] == (
        "| 2023-Q4 | 12.464 | 12.464 |"
    )
