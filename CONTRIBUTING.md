# Contributing

Thanks for helping to keep the OeMAG Feed-in Revenue integration correct.

## Reporting a problem

[Open an issue](https://github.com/neuburger123/ha-oemag-market-price/issues) and describe what you
expected and what happened. Attach the diagnostics download (Settings → Devices & services → OeMAG
→ ⋮ → Download diagnostics) if it helps. Don't post your statements, contract numbers or other
personal data.

## Correcting or adding a price

The built-in prices live in [`custom_components/oemag/prices.json`](custom_components/oemag/prices.json):

- `quarterly` – E-Control market price in EUR/MWh for 2003–2023 (one entry per quarter, used for
  each of its months),
- `monthly` – OeMAG market price for photovoltaics in ct/kWh since 2024, with its `basis`
  (`day_ahead`, `floor_60` or `cap`).

Every entry has a `source`. New monthly prices don't need a pull request of your own: the workflow
`Update prices` reads the OeMAG page on days 1–10 of each month and opens one by itself
(`scripts/update_prices.py`). Prices you set in your own price table are kept in Home Assistant
and are never replaced by a new `prices.json`.

To correct or add a price:

1. Change or add the entry and put the published source in `source` (for example
   `OeMAG, oem-ag.at/marktpreis` or the name of the PDF).
2. Run the tests (`pytest`); they check that the table has no gaps and that every value is
   plausible.
3. Open a pull request and link the page or document the price comes from.

Prices that only appear on your own OeMAG statement belong in the integration's price table, not
in `prices.json`.

## Development

- Code style: `ruff check` and `ruff format`.
- Tests: `pip install -r requirements_test.txt`, then `pytest`.
- The integration targets Home Assistant 2026.9 or newer and uses `probatio` for schemas.
