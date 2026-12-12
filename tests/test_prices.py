"""Tests for the price table and the OeMAG page parser."""

import json
from pathlib import Path
import re

import pytest

from custom_components.oemag.prices import (
    BASIS_CAP,
    BASIS_DAY_AHEAD,
    BASIS_FLOOR_60,
    BASIS_QUARTERLY,
    BUILTIN_PRICES,
    SOURCE_MANUAL,
    SOURCE_WEB,
    MonthPrice,
    PriceParseError,
    changed_months,
    classify_basis,
    is_month_key,
    merge_prices,
    parse_marktpreis_html,
    resolve_price,
)

FIXTURE = Path(__file__).parent / "fixtures" / "marktpreis_2026.html"
PRICES_JSON = Path(__file__).parents[1] / "custom_components" / "oemag" / "prices.json"


def test_parse_page() -> None:
    """The 2026 table of the OeMAG page is read completely."""
    prices = parse_marktpreis_html(FIXTURE.read_text(encoding="utf-8"))

    assert sorted(prices) == [f"2026-{m:02d}" for m in range(1, 12)]
    assert prices["2026-01"].ct_per_kwh == 8.842
    assert prices["2026-03"].ct_per_kwh == 5.720
    assert prices["2026-11"].ct_per_kwh == 14.874
    assert prices["2026-11"].source == SOURCE_WEB
    assert [prices[f"2026-{m:02d}"].basis for m in range(1, 12)] == [
        BASIS_CAP,
        BASIS_DAY_AHEAD,
        BASIS_DAY_AHEAD,
        BASIS_FLOOR_60,
        BASIS_FLOOR_60,
        BASIS_FLOOR_60,
        BASIS_FLOOR_60,
        BASIS_DAY_AHEAD,
        BASIS_DAY_AHEAD,
        BASIS_CAP,
        BASIS_CAP,
    ]


def test_parsed_page_matches_builtin_table() -> None:
    """Web values and built-in values agree for 2026."""
    prices = parse_marktpreis_html(FIXTURE.read_text(encoding="utf-8"))

    for key, price in prices.items():
        assert BUILTIN_PRICES[key].ct_per_kwh == price.ct_per_kwh
        assert BUILTIN_PRICES[key].basis == price.basis


@pytest.mark.parametrize(
    "html",
    [
        pytest.param("<html><body>Wartung</body></html>", id="no_table"),
        pytest.param(
            "<p>Marktpreise 2026</p><table><tr><th>Fall 1</th></tr>"
            "<tr><td>x</td></tr></table>",
            id="other_table",
        ),
        pytest.param(
            "<table><tr><th>Monat</th><th>Marktpreis Photovoltaik</th></tr>"
            "<tr><td>Mai</td><td>6,772 ct/kWh</td></tr></table>",
            id="no_year",
        ),
    ],
)
def test_parse_errors(html: str) -> None:
    """Pages without a usable table raise an error."""
    with pytest.raises(PriceParseError):
        parse_marktpreis_html(html)


def test_parse_handles_month_spellings_and_empty_rows() -> None:
    """Januar/Feber spellings work and rows without a price are skipped."""
    html = (
        "<p><strong>Marktpreise 2027</strong></p>"
        "<table><thead><tr><th>Monat</th><th>Marktpreis Photovoltaik<br>und andere</th>"
        "<th>Kommentar</th></tr></thead><tbody>"
        "<tr><td>Januar&nbsp;</td><td><p>9,1 ct/kWh</p></td><td>Day-Ahead</td></tr>"
        "<tr><td>Feber</td><td>8 ct/kWh</td><td></td></tr>"
        "<tr><td>März</td><td></td><td></td></tr>"
        "</tbody></table>"
    )
    prices = parse_marktpreis_html(html)

    assert prices == {
        "2027-01": MonthPrice(9.1, BASIS_DAY_AHEAD, SOURCE_WEB),
        "2027-02": MonthPrice(8.0, None, SOURCE_WEB),
    }


@pytest.mark.parametrize(
    ("cell", "ct_per_kwh"),
    [("14,874 ct/kWh", 14.874), ("9.5 ct/kWh", 9.5), ("14.874 ct", 14.874)],
)
def test_parse_decimal_point_or_comma(cell: str, ct_per_kwh: float) -> None:
    """A price is read whole with a decimal comma or a decimal point."""
    html = (
        "<p>Marktpreise 2027</p><table><tr><th>Monat</th>"
        "<th>Photovoltaik</th></tr>"
        f"<tr><td>Jänner</td><td>{cell}</td></tr></table>"
    )

    assert parse_marktpreis_html(html)["2027-01"].ct_per_kwh == ct_per_kwh


def test_resolve_price() -> None:
    """Known months are final, later months use the latest earlier price."""
    prices = {
        "2026-10": MonthPrice(14.874, None, SOURCE_WEB),
        "2026-11": MonthPrice(14.0, None, SOURCE_WEB),
    }

    assert resolve_price(prices, "2026-11") == (prices["2026-11"], False)
    assert resolve_price(prices, "2027-01") == (prices["2026-11"], True)
    assert resolve_price(prices, "2026-01") == (None, True)


def test_merge_and_changed_months() -> None:
    """Later layers win, and changes are detected per month."""
    manual = {"2023-12": MonthPrice(12.5, None, SOURCE_MANUAL)}
    web = {"2026-12": MonthPrice(13.0, None, SOURCE_WEB)}
    merged = merge_prices(BUILTIN_PRICES, web, manual)

    assert merged["2023-12"].ct_per_kwh == 12.5
    assert merged["2026-12"].source == SOURCE_WEB
    assert changed_months(BUILTIN_PRICES, merged) == {"2023-12", "2026-12"}


@pytest.mark.parametrize(
    ("value", "valid"),
    [("2026-01", True), ("2026-12", True), ("2026-13", False), ("26-01", False)],
)
def test_is_month_key(value: str, valid: bool) -> None:
    """Month keys must look like YYYY-MM."""
    assert is_month_key(value) is valid


@pytest.mark.parametrize(
    ("comment", "basis"),
    [
        ("60% des Marktpreises gemäß § 41 Abs. 1 ÖSG abzügl. Aufwand", BASIS_FLOOR_60),
        ("durchschnittlich mengengewichteter Day-Ahead-Stundenpreis", BASIS_DAY_AHEAD),
        (
            "Marktpreis gem. § 41 Abs. 1 ÖSG abzügl. Aufwand Ausgleichsenergie",
            BASIS_CAP,
        ),
        ("", None),
    ],
)
def test_classify_basis(comment: str, basis: str | None) -> None:
    """OeMAG comments map to fixed, translatable basis keys."""
    assert classify_basis(comment) == basis


def test_builtin_table_has_no_gaps() -> None:
    """Every month from 2003-01 to the newest built-in month has a price."""
    last = max(BUILTIN_PRICES)
    expected = [
        f"{year}-{month:02d}"
        for year in range(2003, int(last[:4]) + 1)
        for month in range(1, 13)
        if f"{year}-{month:02d}" <= last
    ]

    assert sorted(BUILTIN_PRICES) == expected


@pytest.mark.parametrize(
    ("month", "ct_per_kwh", "basis"),
    [
        ("2003-01", 2.45, BASIS_QUARTERLY),
        ("2022-11", 51.45, BASIS_QUARTERLY),
        ("2023-10", 12.464, BASIS_QUARTERLY),
        ("2023-12", 12.464, BASIS_QUARTERLY),
        ("2024-01", 8.137, BASIS_DAY_AHEAD),
    ],
)
def test_builtin_quarterly_prices(month: str, ct_per_kwh: float, basis: str) -> None:
    """Quarterly prices apply to each month of the quarter, in ct/kWh."""
    assert BUILTIN_PRICES[month].ct_per_kwh == ct_per_kwh
    assert BUILTIN_PRICES[month].basis == basis


def test_prices_json_is_valid() -> None:
    """Every built-in price has a plausible value, a known basis and a source."""
    data = json.loads(PRICES_JSON.read_text(encoding="utf-8"))

    for quarter, entry in data["quarterly"].items():
        assert re.fullmatch(r"\d{4}-Q[1-4]", quarter)
        assert 0 < entry["eur_per_mwh"] < 1000
        assert entry["source"]
    for month, entry in data["monthly"].items():
        assert is_month_key(month)
        assert 0 < entry["ct_per_kwh"] < 100
        assert entry["basis"] in {BASIS_DAY_AHEAD, BASIS_FLOOR_60, BASIS_CAP}
        assert entry["source"]
    assert not {q[:4] for q in data["quarterly"]} & {m[:4] for m in data["monthly"]}
