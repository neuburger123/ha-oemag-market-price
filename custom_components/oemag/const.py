"""Constants for the OeMAG integration."""

from datetime import timedelta
from enum import StrEnum

DOMAIN = "oemag"

STATISTIC_ID = f"{DOMAIN}:feed_in_revenue"
STATISTIC_NAME = "OeMAG feed-in revenue"
STATISTIC_UNIT = "EUR"

CONF_EXPORT_STATISTIC = "export_statistic"
CONF_PRICE_URL = "price_url"
CONF_MANUAL_PRICES = "manual_prices"

PRICE_URL = "https://www.oem-ag.at/marktpreis"
PROJECT_URL = "https://github.com/neuburger123/ha-oemag-market-price"
PRICE_TIMEZONE = "Europe/Vienna"

RUN_MINUTE = 7
# Each installation downloads the prices once a night at its own random time.
FETCH_WINDOW_START = timedelta(hours=3)
FETCH_WINDOW_END = timedelta(hours=6)
FETCH_RETRY_INTERVAL = timedelta(minutes=30)
FETCH_ISSUE_AFTER = timedelta(days=3)
# A reload within this time after a download does not download again.
FETCH_AFTER_RELOAD = timedelta(hours=1)

# Fired once for each newly published monthly price, after the revenue of that
# month has been recalculated with it.
EVENT_PRICE_PUBLISHED = f"{DOMAIN}_price_published"
# Only months this many months before the current one or later fire the event,
# so a first download long after a release does not fire one per missing month.
EVENT_MAX_AGE_MONTHS = 3

ISSUE_FETCH_FAILED = "price_fetch_failed"
ISSUE_PRICE_MISSING = "price_missing"
ISSUE_METER_MISSING = "meter_missing"


class OemagService(StrEnum):
    """Actions of the integration."""

    RECALCULATE = "recalculate"
    SET_PRICE = "set_price"


class OemagServiceArgument(StrEnum):
    """Fields of the actions."""

    FROM_DATE = "from_date"
    MONTH = "month"
    PRICE = "price"
