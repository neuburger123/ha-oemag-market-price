"""Tests for scripts/update_prices.py, the scheduled price update."""

import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest

from custom_components.oemag.prices import MonthPrice

ROOT = Path(__file__).parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "marktpreis_2026.html"
PRICES_JSON = ROOT / "custom_components" / "oemag" / "prices.json"

_spec = importlib.util.spec_from_file_location(
    "update_prices", ROOT / "scripts" / "update_prices.py"
)
assert _spec is not None and _spec.loader is not None
update_prices = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = update_prices
_spec.loader.exec_module(update_prices)


@pytest.fixture
def prices_file(tmp_path: Path) -> Path:
    """Return a copy of the built-in price table."""
    path = tmp_path / "prices.json"
    shutil.copy(PRICES_JSON, path)
    return path


def _edit(path: Path, change) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data["monthly"])
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", "utf-8")


def _run(prices_file: Path, tmp_path: Path) -> int:
    return update_prices.main(
        [
            "--html",
            str(FIXTURE),
            "--prices",
            str(prices_file),
            "--body",
            str(tmp_path / "body.md"),
            "--message",
            str(tmp_path / "message.txt"),
        ]
    )


def test_no_change_leaves_file_untouched(
    prices_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The built-in table already has every price of the page."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    before = prices_file.read_text("utf-8")

    assert _run(prices_file, tmp_path) == 0

    assert prices_file.read_text("utf-8") == before
    assert not (tmp_path / "body.md").exists()
    assert output.read_text(encoding="utf-8") == "changed<<__EOF__\nfalse\n__EOF__\n"


def test_new_month_is_added(
    prices_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A month missing in the table is added in place, with its source."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    _edit(prices_file, lambda monthly: monthly.pop("2026-11"))

    assert _run(prices_file, tmp_path) == 0

    # The file is written in the same format, so the diff is the new entry only.
    assert prices_file.read_text("utf-8") == PRICES_JSON.read_text("utf-8")
    outputs = output.read_text(encoding="utf-8")
    assert "title<<__EOF__\nAdd OeMAG market price for 2026-11\n" in outputs
    assert "branch<<__EOF__\nauto/prices-2026-11\n" in outputs
    body = (tmp_path / "body.md").read_text(encoding="utf-8")
    assert "| 2026-11 | 14.874 ct/kWh | cap | new |" in body
    assert "WARNING" not in body
    assert (tmp_path / "message.txt").read_text(encoding="utf-8") == (
        "Add OeMAG market price for 2026-11\n"
        "\n"
        "Read from https://www.oem-ag.at/marktpreis.\n"
        "\n"
        "- 2026-11: 14.874 ct/kWh, cap\n"
    )


def test_changed_price_is_flagged(prices_file: Path, tmp_path: Path) -> None:
    """A changed published price is replaced and called out for review."""
    _edit(
        prices_file,
        lambda monthly: monthly["2026-10"].update(ct_per_kwh=9.9, basis="day_ahead"),
    )

    assert _run(prices_file, tmp_path) == 0

    assert prices_file.read_text("utf-8") == PRICES_JSON.read_text("utf-8")
    body = (tmp_path / "body.md").read_text(encoding="utf-8")
    assert "| 2026-10 | 14.874 ct/kWh | cap | **9.9 ct/kWh, day_ahead** |" in body
    assert "An already published price changed" in body
    message = (tmp_path / "message.txt").read_text(encoding="utf-8")
    assert message.startswith("Update OeMAG market price for 2026-10\n\n")
    assert "- 2026-10: 14.874 ct/kWh, cap (was 9.9, day_ahead)\n" in message


def test_several_months_and_unknown_basis() -> None:
    """Several months share one title; an unread basis is pointed out."""
    data = {"monthly": {"2024-01": {"ct_per_kwh": 8.0, "basis": "day_ahead"}}}
    web = {
        "2023-12": MonthPrice(9.0, "day_ahead", "web"),
        "2024-02": MonthPrice(7.0, "day_ahead", "web"),
        "2024-03": MonthPrice(6.0, None, "web"),
    }

    changes = update_prices.update_table(data, web)
    title, body = update_prices.describe(changes)

    # Months before the monthly table belong to the quarterly prices.
    assert [change.month for change in changes] == ["2024-02", "2024-03"]
    assert list(data["monthly"]) == ["2024-01", "2024-02", "2024-03"]
    assert title == "Add OeMAG market prices for 2024-02 to 2024-03"
    assert len(title) <= 50
    assert "| 2024-03 | 6.0 ct/kWh | **unknown** | new |" in body
    assert "basis of a month could not be read" in body
