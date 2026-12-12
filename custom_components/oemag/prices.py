"""OeMAG market prices: built-in table, HTML parser and monthly lookup.

This module has no Home Assistant imports so it can be tested on its own.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unicodedata

SOURCE_BUILTIN = "builtin"
SOURCE_WEB = "web"
SOURCE_MANUAL = "manual"

BASIS_QUARTERLY = "quarterly"
BASIS_DAY_AHEAD = "day_ahead"
BASIS_FLOOR_60 = "floor_60"
BASIS_CAP = "cap"


@dataclass(frozen=True, slots=True)
class MonthPrice:
    """Market price for photovoltaics of one month."""

    ct_per_kwh: float
    basis: str | None
    source: str


_PRICES_FILE = Path(__file__).with_name("prices.json")


def _load_builtin_prices(path: Path) -> dict[str, MonthPrice]:
    """Read the built-in prices; a quarterly price applies to each of its months."""
    data = json.loads(path.read_text(encoding="utf-8"))
    prices: dict[str, MonthPrice] = {}
    for quarter, entry in data["quarterly"].items():
        year, q = int(quarter[:4]), int(quarter[-1])
        for month in range(q * 3 - 2, q * 3 + 1):
            prices[month_key(year, month)] = MonthPrice(
                round(entry["eur_per_mwh"] / 10, 3), BASIS_QUARTERLY, SOURCE_BUILTIN
            )
    for key, entry in data["monthly"].items():
        prices[key] = MonthPrice(entry["ct_per_kwh"], entry["basis"], SOURCE_BUILTIN)
    return dict(sorted(prices.items()))


_MONTHS = {
    "jänner": 1,
    "jaenner": 1,
    "januar": 1,
    "feber": 2,
    "februar": 2,
    "märz": 3,
    "maerz": 3,
    "april": 4,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "august": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "dezember": 12,
}
_YEAR_RE = re.compile(r"Marktpreise\s+(\d{4})")
_PRICE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*ct", re.IGNORECASE)
_KEY_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class PriceParseError(Exception):
    """The OeMAG page did not contain a readable price table."""


def month_key(year: int, month: int) -> str:
    """Return the key used for a month, e.g. ``2026-01``."""
    return f"{year:04d}-{month:02d}"


def is_month_key(value: str) -> bool:
    """Return True for a valid ``YYYY-MM`` key."""
    return bool(_KEY_RE.match(value))


def classify_basis(comment: str) -> str | None:
    """Map the OeMAG comment of a month to a basis key."""
    text = comment.casefold()
    if "60" in text and "%" in text:
        return BASIS_FLOOR_60
    if "day-ahead" in text:
        return BASIS_DAY_AHEAD
    if "§ 41" in text or "§41" in text:
        return BASIS_CAP
    return None


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).replace("\xa0", " ").split())


class _TableCollector(HTMLParser):
    """Collect tables with the latest ``Marktpreise YYYY`` heading before them."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[tuple[int | None, list[list[str]]]] = []
        self._year: int | None = None
        self._depth = 0
        self._rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._rows = []
        elif self._depth == 1 and tag == "tr":
            self._row = []
        elif self._depth == 1 and tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._depth:
            self._depth -= 1
            if self._depth == 0:
                self.tables.append((self._year, self._rows))
        elif self._depth == 1 and tag in ("td", "th") and self._cell is not None:
            if self._row is not None:
                self._row.append(_norm("".join(self._cell)))
            self._cell = None
        elif self._depth == 1 and tag == "tr" and self._row is not None:
            self._rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)
        elif self._depth == 0 and (match := _YEAR_RE.search(_norm(data))):
            self._year = int(match.group(1))


def parse_marktpreis_html(html: str) -> dict[str, MonthPrice]:
    """Parse the photovoltaics prices from oem-ag.at/marktpreis."""
    collector = _TableCollector()
    collector.feed(html)
    collector.close()

    result: dict[str, MonthPrice] = {}
    for year, rows in collector.tables:
        if year is None or not rows:
            continue
        header = [cell.casefold() for cell in rows[0]]
        pv_col = next((i for i, h in enumerate(header) if "photovoltaik" in h), None)
        if pv_col is None:
            continue
        basis_col = next((i for i, h in enumerate(header) if "kommentar" in h), None)
        for row in rows[1:]:
            if len(row) <= pv_col or not row[0]:
                continue
            month = _MONTHS.get(row[0].split()[0].casefold())
            price = _PRICE_RE.search(row[pv_col])
            if month is None or price is None:
                continue
            value = float(price.group(1).replace(",", "."))
            if not 0 < value < 100:
                continue
            basis = (
                classify_basis(row[basis_col])
                if basis_col is not None and len(row) > basis_col
                else None
            )
            result[month_key(year, month)] = MonthPrice(value, basis, SOURCE_WEB)

    if not result:
        raise PriceParseError("No photovoltaics price table found")
    return result


def merge_prices(*layers: Mapping[str, MonthPrice]) -> dict[str, MonthPrice]:
    """Merge price tables; later layers win."""
    merged: dict[str, MonthPrice] = {}
    for layer in layers:
        merged.update(layer)
    return merged


def resolve_price(
    prices: Mapping[str, MonthPrice], key: str
) -> tuple[MonthPrice | None, bool]:
    """Return the price for a month and whether it is provisional.

    A month without a published price uses the latest earlier month.
    """
    if (price := prices.get(key)) is not None:
        return price, False
    earlier = [k for k in prices if k < key]
    if not earlier:
        return None, True
    return prices[max(earlier)], True


def changed_months(
    old: Mapping[str, MonthPrice], new: Mapping[str, MonthPrice]
) -> set[str]:
    """Return the months whose price value differs between two tables."""

    def value(table: Mapping[str, MonthPrice], key: str) -> float | None:
        price = table.get(key)
        return None if price is None else price.ct_per_kwh

    return {
        key for key in old.keys() | new.keys() if value(old, key) != value(new, key)
    }


BUILTIN_PRICES: dict[str, MonthPrice] = _load_builtin_prices(_PRICES_FILE)
EARLIEST_MONTH = min(BUILTIN_PRICES)
