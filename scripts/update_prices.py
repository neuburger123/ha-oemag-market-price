"""Add newly published OeMAG prices to the built-in price table.

Reads oem-ag.at/marktpreis with the integration's own parser and writes new or
changed monthly prices to custom_components/oemag/prices.json. Used by the
workflow .github/workflows/update-prices.yml, which opens a pull request with
the result; it can also be run by hand:

    python scripts/update_prices.py [--html saved-page.html]
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import ModuleType
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "oemag"
PRICES_JSON = INTEGRATION / "prices.json"
PRICE_URL = "https://www.oem-ag.at/marktpreis"
SOURCE = "OeMAG, oem-ag.at/marktpreis"
USER_AGENT = "ha-oemag-market-price price update"


def load_prices_module() -> ModuleType:
    """Load prices.py without the package, which needs Home Assistant."""
    spec = importlib.util.spec_from_file_location(
        "oemag_prices", INTEGRATION / "prices.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@dataclass(frozen=True, slots=True)
class Change:
    """One month whose built-in price is added or replaced."""

    month: str
    ct_per_kwh: float
    basis: str | None
    old_ct_per_kwh: float | None
    old_basis: str | None

    @property
    def is_new(self) -> bool:
        """Return True if the month had no built-in price yet."""
        return self.old_ct_per_kwh is None


def update_table(data: dict, web: dict) -> list[Change]:
    """Apply the web prices to the monthly table and return the changes.

    Only months from the first monthly entry on are taken; earlier months use
    the quarterly E-Control prices.
    """
    monthly: dict = data["monthly"]
    first = min(monthly)
    changes: list[Change] = []
    for month, price in sorted(web.items()):
        if month < first:
            continue
        old = monthly.get(month)
        if (
            old is not None
            and old["ct_per_kwh"] == price.ct_per_kwh
            and old["basis"] == price.basis
        ):
            continue
        changes.append(
            Change(
                month,
                price.ct_per_kwh,
                price.basis,
                None if old is None else old["ct_per_kwh"],
                None if old is None else old["basis"],
            )
        )
        monthly[month] = {
            "ct_per_kwh": price.ct_per_kwh,
            "basis": price.basis,
            "source": SOURCE,
        }
    data["monthly"] = dict(sorted(monthly.items()))
    return changes


def describe(changes: list[Change]) -> tuple[str, str]:
    """Return the pull request title and body for the changes."""
    months = [change.month for change in changes]
    verb = "Add" if all(change.is_new for change in changes) else "Update"
    noun = "price" if len(months) == 1 else "prices"
    span = months[0] if len(months) == 1 else f"{months[0]} to {months[-1]}"
    title = f"{verb} OeMAG market {noun} for {span}"

    lines = [
        f"Prices read from {PRICE_URL} by the scheduled price update.",
        "",
        "| Month | Price | Basis | Before |",
        "| --- | --- | --- | --- |",
    ]
    for change in changes:
        before = (
            "new"
            if change.is_new
            else f"**{change.old_ct_per_kwh} ct/kWh, {change.old_basis}**"
        )
        basis = change.basis or "**unknown**"
        lines.append(
            f"| {change.month} | {change.ct_per_kwh} ct/kWh | {basis} | {before} |"
        )
    lines.append("")
    if any(not change.is_new for change in changes):
        lines.append(
            "> [!WARNING]\n> An already published price changed. Check the page "
            "before merging."
        )
        lines.append("")
    if any(change.basis is None for change in changes):
        lines.append(
            "> [!WARNING]\n> The basis of a month could not be read from the "
            "comment column; the tests fail until it is set by hand."
        )
        lines.append("")
    lines.append(
        "Check the prices against the page, then merge. A release is not needed "
        "for every price: the integration also downloads the prices itself."
    )
    return title, "\n".join(lines) + "\n"


def commit_message(title: str, changes: list[Change]) -> str:
    """Return a commit message: the title, a blank line and one line per month."""
    lines = [title, "", f"Read from {PRICE_URL}.", ""]
    for change in changes:
        line = f"- {change.month}: {change.ct_per_kwh} ct/kWh, {change.basis}"
        if not change.is_new:
            line += f" (was {change.old_ct_per_kwh}, {change.old_basis})"
        lines.append(line)
    return "\n".join(lines) + "\n"


def fetch(url: str) -> str:
    """Download the OeMAG price page."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def write_output(name: str, value: str) -> None:
    """Pass a value to later workflow steps (multi-line safe)."""
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as output:
        output.write(f"{name}<<__EOF__\n{value}\n__EOF__\n")


def main(argv: list[str] | None = None) -> int:
    """Update prices.json and report the result."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--html", type=Path, help="parse a saved page instead")
    parser.add_argument("--prices", type=Path, default=PRICES_JSON)
    parser.add_argument("--body", type=Path, help="write the PR body to this file")
    parser.add_argument(
        "--message", type=Path, help="write the commit message to this file"
    )
    args = parser.parse_args(argv)

    prices = load_prices_module()
    html = args.html.read_text(encoding="utf-8") if args.html else fetch(PRICE_URL)
    web = prices.parse_marktpreis_html(html)

    data = json.loads(args.prices.read_text(encoding="utf-8"))
    changes = update_table(data, web)
    if not changes:
        print("No new or changed prices.")
        write_output("changed", "false")
        return 0

    args.prices.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    title, body = describe(changes)
    print(title)
    print(body)
    if args.body:
        args.body.write_text(body, encoding="utf-8")
    if args.message:
        args.message.write_text(commit_message(title, changes), encoding="utf-8")
    write_output("changed", "true")
    write_output("title", title)
    write_output("branch", f"auto/prices-{changes[-1].month}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
