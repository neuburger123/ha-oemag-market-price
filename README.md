<img src="https://raw.githubusercontent.com/neuburger123/ha-oemag-market-price/main/custom_components/oemag/brand/icon@2x.png" alt="OeMAG Feed-in Revenue icon" width="128" align="right">

# OeMAG Feed-in Revenue for Home Assistant

[![Release](https://img.shields.io/github/v/release/neuburger123/ha-oemag-market-price)](https://github.com/neuburger123/ha-oemag-market-price/releases/latest)
[![Marketplace custom repository](https://img.shields.io/badge/Marketplace-custom%20repository-41BDF5.svg)](#installation)
[![Home Assistant 2026.9+](https://img.shields.io/badge/Home%20Assistant-2026.9%2B-41BDF5?logo=homeassistant&logoColor=white)](#requirements)
[![Validate](https://github.com/neuburger123/ha-oemag-market-price/actions/workflows/validate.yml/badge.svg)](https://github.com/neuburger123/ha-oemag-market-price/actions/workflows/validate.yml)

**Your PV feed-in revenue with the monthly OeMAG market price, in the Home Assistant Energy
Dashboard – including your whole history.**

[**Deutsch**](#auf-deutsch) · [Requirements](#requirements) · [Installation](#installation) ·
[Energy Dashboard](#energy-dashboard) · [Configuration](#configuration) · [FAQ](#faq)

![Home Assistant Energy Dashboard; the cost next to the total includes the feed-in revenue (values blurred)](https://raw.githubusercontent.com/neuburger123/ha-oemag-market-price/main/docs/images/energy-dashboard.jpg)

In Austria, OeMAG buys the electricity that PV systems with a market price contract feed into
the grid. It pays a different price every month and publishes it only at the beginning of the
following month. A fixed feed-in price in Home Assistant is therefore always wrong. This
integration calculates your revenue hour by hour with the real price of each month and writes it
as a statistic the Energy Dashboard uses directly.

## Highlights

- **The real price of every month:** OeMAG market prices for photovoltaics since 2024 and the
  quarterly market prices of E-Control for 2003–2023 are built in.
- **Your full history:** all past hours of your feed-in meter are calculated during setup.
- **Provisional months become final:** the current month is calculated with the latest known
  price and recalculated automatically as soon as OeMAG publishes the real one.
- **Notification when a new price is out:** the event `oemag_price_published` carries the
  month, the price and your revenue of that month.
- **Your own prices:** a price table with every month; set a value from your OeMAG statement and
  it is used from then on.
- **Automatic updates:** new hours every hour, prices once a night (and after a start of Home Assistant,
  unless the last download is less than an hour old).
- **Private:** connects only to oem-ag.at and sends no telemetry or analytics.
- **German and English:** setup, settings, help page and entities are translated.

## Requirements

- **Home Assistant 2026.9.0** or newer. The integration uses `probatio`, which replaced
  `voluptuous` for forms and actions in Home Assistant 2026.9; older versions can't load it, and
  the Marketplace doesn't offer it there.
- A **feed-in meter with long-term statistics**: an energy sensor in kWh for the electricity fed
  into the grid, for example the grid export total of your inverter.
- A **market price contract with OeMAG** (Marktpreisvertrag). Fixed feed-in tariffs aren't
  covered.

> [!NOTE]
> **Unofficial integration.** This project is not affiliated with or endorsed by OeMAG
> Abwicklungsstelle für Ökostrom AG. It reads the prices OeMAG publishes on its website.

> [!IMPORTANT]
> **The current month is provisional.** OeMAG publishes the price of a month in the first days
> of the following month. Until then the month is calculated with the latest known price, so its
> revenue can still change.

## Installation

### With the Marketplace (recommended)

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=neuburger123&repository=ha-oemag-market-price&category=integration)

1. Select the button above, or open the **Marketplace** in Home Assistant, select **⋮ → Custom
   repositories** and add `https://github.com/neuburger123/ha-oemag-market-price` with the
   category **Integration**.
2. Open **OeMAG Feed-in Revenue** and select **Download**.
3. Restart Home Assistant.

### Manual installation

Download the [latest release](https://github.com/neuburger123/ha-oemag-market-price/releases/latest),
copy the `custom_components/oemag` folder into the `custom_components` folder of your Home
Assistant configuration, and restart Home Assistant.

## Setup

[![Open your Home Assistant instance and start setting up OeMAG.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=oemag)

1. Go to **Settings → Devices & services → Add integration** and search for **OeMAG**.
2. Select your grid feed-in meter. A matching energy sensor is suggested.

An **OeMAG** service with its sensors appears, and the revenue of your whole recorded history is
calculated right away.

## Energy Dashboard

Go to **Settings → Dashboards → Energy**, edit the **grid feed-in** under *Electricity grid* and
set:

| Field | Value |
| --- | --- |
| Compensation | **Use a statistic** |
| Statistic | **OeMAG feed-in revenue** (`oemag:feed_in_revenue`) |

> [!WARNING]
> Don't set a fixed feed-in price or a price entity in addition. The statistic already contains
> the revenue in euros; a second price would count it twice.

The Energy Dashboard only reads the euro amounts. When a price changes later – for example when
OeMAG publishes the price of the current month – the integration rewrites those hours and the
dashboard shows the corrected amounts, also for past months.

## Configuration

**Settings → Devices & services → OeMAG → Configure** opens a menu:

- **Settings** – grid feed-in meter and the address of the OeMAG price page (change it only if
  OeMAG moves the page). After a meter change the whole history is calculated again.
- **Price table** – all prices in one form, newest first, one section per year (the current year
  is open, until 2023 one price per quarter). Change any number of values and confirm once;
  before saving you see a list of the changes. A changed value becomes your own price, an empty
  field removes it again.
- **Download prices again** – reads the price page now, shows which months would change and asks
  from which day the revenue should be recalculated (2003-01-01 for the whole history).
- **Help** – a short explanation of how the integration works.

![Price table of the OeMAG integration](https://raw.githubusercontent.com/neuburger123/ha-oemag-market-price/main/docs/images/price-table.jpg)

### Where the prices come from

1. **Your own prices** from the price table – always used first.
2. **Downloaded prices** from [oem-ag.at/marktpreis](https://www.oem-ag.at/marktpreis) – once a
   night at a random time between 03:00 and 06:00 (each installation at its own time) and after
   a start of Home Assistant (unless the last download is less than an hour old). A failed
   download is retried every hour.
3. **Built-in prices** in [`prices.json`](custom_components/oemag/prices.json), with the source
   of every value:
   - 2003–2023: quarterly market price of E-Control (Marktpreis gemäß § 20 ÖSG 2002 / § 41 ÖSG
     2012), which OeMAG paid for every month of the quarter;
   - since 2024: monthly OeMAG market price for photovoltaics (the deduction for balancing energy
     is already included).

## Sensors

Entity IDs are the same in every language; the names shown are translated.

| Sensor | Entity ID | What it shows |
| --- | --- | --- |
| Market price latest published | `sensor.oemag_market_price` | latest price OeMAG published, in ct/kWh; attributes month, basis, source |
| Price current month | `sensor.oemag_current_price` | price the current month is calculated with; attributes month, basis and status (provisional, final or own price) |
| Revenue this month | `sensor.oemag_revenue_this_month` | EUR, from the statistic |
| Revenue last month | `sensor.oemag_revenue_last_month` | EUR, from the statistic |
| Revenue this year | `sensor.oemag_revenue_this_year` | EUR, from the statistic |
| Revenue since start | `sensor.oemag_revenue_total` | EUR, from the statistic, since the configured start date |
| Last price download | `sensor.oemag_last_price_fetch` | diagnostic |
| Last calculation | `sensor.oemag_last_calculation` | diagnostic, disabled by default |

**Tip:** a tile card can show attributes next to the value. With *State content* set to the state,
`month` and `status`, the current-month tile reads for example `14.874 ct/kWh · 2026-12 · provisional`.

```yaml
type: tile
entity: sensor.oemag_current_price
state_content:
  - state
  - month
  - status
```

## Actions

| Action | What it does |
| --- | --- |
| `oemag.recalculate` | Recalculates the revenue from `from_date`, or everything without a date. |
| `oemag.set_price` | Sets your own price of a month (`month: "2023-12"`, `price: 12.464`); without `price` the own price is removed. Until 2023 prices apply per quarter, so set all three months or use the price table. |

Both actions require an administrator.

## Events

When OeMAG publishes the price of a new month, the integration recalculates that month and then
fires the event `oemag_price_published`:

| Field | Example | Meaning |
| --- | --- | --- |
| `month` | `"2026-11"` | the month of the new price |
| `price` | `14.874` | the published price in ct/kWh |
| `basis` | `"day_ahead"` | how OeMAG determined the price, if stated |
| `revenue` | `48.27` | your revenue of that month in EUR, with the new price |

Only months up to three months back fire the event, so a first download never floods you with
old months. A notification to your phone:

```yaml
triggers:
  - trigger: event
    event_type: oemag_price_published
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: "OeMAG price {{ trigger.event.data.month }}"
      message: >-
        {{ trigger.event.data.price }} ct/kWh,
        revenue {{ trigger.event.data.revenue }} €
```

## FAQ

<details>
<summary><b>Why does the revenue of the current month still change?</b></summary>

OeMAG publishes the price of a month only in the first days of the following month. Until then
the month is calculated with the latest known price. As soon as the real price is published, the
next nightly download picks it up and the month is calculated again.
</details>

<details>
<summary><b>Why is there only one price per quarter before 2024?</b></summary>

Until the end of 2023, OeMAG paid the market price that E-Control set for each quarter. Monthly
prices for photovoltaics exist only since 2024.
</details>

<details>
<summary><b>My OeMAG statement shows a different price. What do I do?</b></summary>

Open **Configure → Price table**, enter the price from your statement for that month (or
quarter) and save. Your own price is always used and the revenue is recalculated from that month.
</details>

<details>
<summary><b>What happens if OeMAG changes its website?</b></summary>

The integration keeps calculating with the prices it knows. After three days without a
successful download, **Settings → Repairs** shows a message. If OeMAG only moved the page, enter
the new address under **Configure → Settings**; otherwise wait for an update of the integration
or enter missing prices in the price table.
</details>

<details>
<summary><b>Are the prices net or gross?</b></summary>

The published market prices are net prices. For private PV systems without VAT this is the amount
OeMAG pays out. If your statement shows VAT, enter the prices from it in the price table.
</details>

<details>
<summary><b>The first hour of my history shows a huge revenue.</b></summary>

Home Assistant computes the energy of the very first hour of a meter's statistics against a total
of 0. If you imported an older history into your meter's statistics and its running total doesn't
start at 0, that whole total lands in the first hour. Correct the meter's statistics so the total
starts at 0 (for example with **Tools → Statistics → Adjust sum**), then run
`oemag.recalculate` without a date.
</details>

<details>
<summary><b>What happens when my meter is replaced or corrected?</b></summary>

An hour in which the meter goes down counts as zero, so a correction never reduces the revenue.
A jump up, however, is paid like real feed-in. Meters with the state class `total_increasing`
handle a replaced meter on their own; for other meters, correct the jump in the meter's
statistics (**Tools → Statistics**) and run `oemag.recalculate` from that day.
</details>

<details>
<summary><b>I have several PV systems with different contracts.</b></summary>

The integration supports one feed-in meter per Home Assistant for now.
</details>

## Privacy

- Home Assistant connects only to `https://www.oem-ag.at` (or the price page you set). There's
  no telemetry or analytics.
- Diagnostics downloads contain the price table, the settings, the nightly download time and the
  last calculation, but no personal data.

## Removal

1. Energy Dashboard → edit the grid feed-in → set the compensation back to "None" (or a fixed
   price).
2. **Settings → Devices & services → OeMAG → ⋮ → Delete.** This also deletes the statistic
   `oemag:feed_in_revenue` and the stored prices.
3. **Marketplace → OeMAG Feed-in Revenue → ⋮ → Remove**, then restart Home Assistant.

## Troubleshooting

- **Settings → Repairs** shows a message when the prices couldn't be downloaded for three days
  or when the price of the previous month is still missing on the 20th.
- **Download diagnostics** (Settings → Devices & services → OeMAG → ⋮) and attach it to an issue.
- **Debug logging:** Settings → Devices & services → OeMAG → ⋮ → *Enable debug logging*; the log
  shows every download and how many hours were written.

## Help and contributing

- **Something isn't working?** [Open an issue](https://github.com/neuburger123/ha-oemag-market-price/issues).
- **A price is wrong or missing?** See [CONTRIBUTING.md](CONTRIBUTING.md) – a price correction is
  a one-line change in `prices.json`.

## Auf Deutsch

**OeMAG Feed-in Revenue** berechnet den Erlös deiner PV-Einspeisung mit dem monatlichen
OeMAG-Marktpreis und zeigt ihn im Energie-Dashboard von Home Assistant – Stunde für Stunde und für
die ganze aufgezeichnete Historie. Der laufende Monat wird vorläufig mit dem letzten bekannten
Preis gerechnet und automatisch korrigiert, sobald die OeMAG den echten Preis veröffentlicht.
Eingebaut sind die OeMAG-Monatspreise seit 2024 und die Quartalspreise der E-Control 2003–2023.

**Voraussetzungen:** Home Assistant ab 2026.9.0, ein Zähler für die Netzeinspeisung mit
Langzeitstatistik (z. B. die Gesamt-Einspeisung des Wechselrichters) und ein Marktpreisvertrag mit
der OeMAG.

**So richtest du sie ein:**

1. Füge im **Marketplace** unter **⋮ → Benutzerdefinierte Repositories** dieses Repository mit
   der Kategorie **Integration** hinzu, lade **OeMAG Feed-in Revenue** herunter und starte Home
   Assistant neu.
2. Wähle **Einstellungen → Geräte & Dienste → Integration hinzufügen → OeMAG** und deinen Zähler
   für die Netzeinspeisung.
3. Bearbeite unter **Einstellungen → Dashboards → Energie** die Netzeinspeisung und wähle bei der
   Vergütung **„Statistik verwenden“ → „OeMAG feed-in revenue“**. Trage keinen zusätzlichen festen
   Einspeisepreis ein.

Eigene Preise (z. B. laut OeMAG-Gutschrift) trägst du unter **Konfigurieren → Preistabelle** ein.
Alle weiteren Details findest du in den englischen Abschnitten oben.

---

This is an unofficial, community-maintained project. It is not affiliated with or endorsed by
OeMAG Abwicklungsstelle für Ökostrom AG. Licensed under the [MIT License](LICENSE).
