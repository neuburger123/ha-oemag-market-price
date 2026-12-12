"""Fixtures for the OeMAG tests."""

from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.oemag.const import (
    CONF_EXPORT_STATISTIC,
    DOMAIN,
    PRICE_URL,
)

EXPORT_STATISTIC = "sensor.grid_export_total"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    recorder_mock: None, enable_custom_integrations: None
) -> None:
    """Start the recorder before hass and load integrations from custom_components."""


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return the config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="OeMAG",
        data={CONF_EXPORT_STATISTIC: EXPORT_STATISTIC},
    )


@pytest.fixture
def price_page() -> str:
    """Return the OeMAG price page."""
    return (FIXTURES / "marktpreis_2026.html").read_text(encoding="utf-8")


@pytest.fixture
def mock_price_page(aioclient_mock, price_page: str) -> None:
    """Serve the OeMAG price page."""
    aioclient_mock.get(PRICE_URL, text=price_page)


@pytest.fixture
def mock_setup_entry() -> Generator[None]:
    """Do not set up the entry in config flow tests."""
    with patch("custom_components.oemag.async_setup_entry", return_value=True):
        yield
