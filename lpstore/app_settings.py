"""Settings for the LP Store Analyzer. Override any of these in your Alliance Auth local.py."""

from django.conf import settings


def _setting(name, default):
    return getattr(settings, name, default)


# ESI identifies callers by User-Agent. CCP asks for contact details in it.
LPSTORE_USER_AGENT = _setting(
    "LPSTORE_USER_AGENT",
    "aa-lpstore/0.1 (Alliance Auth LP Store Analyzer; set LPSTORE_USER_AGENT with your contact)",
)
LPSTORE_ESI_BASE_URL = _setting("LPSTORE_ESI_BASE_URL", "https://esi.evetech.net")
# ESI versioning: every request sends this as X-Compatibility-Date.
LPSTORE_ESI_COMPATIBILITY_DATE = _setting("LPSTORE_ESI_COMPATIBILITY_DATE", "2025-12-16")
LPSTORE_REQUEST_TIMEOUT = _setting("LPSTORE_REQUEST_TIMEOUT", 30)

# Market hub used for prices and volume. Defaults: The Forge / Jita IV - Moon 4 - Caldari Navy Assembly Plant.
LPSTORE_MARKET_REGION_ID = _setting("LPSTORE_MARKET_REGION_ID", 10000002)
LPSTORE_MARKET_STATION_ID = _setting("LPSTORE_MARKET_STATION_ID", 60003760)

# Fees applied when selling the LP product. Defaults assume Accounting V and Broker Relations V
# with no faction/corp standings in Jita. Set them to match your own character.
LPSTORE_SALES_TAX = _setting("LPSTORE_SALES_TAX", 0.03375)
LPSTORE_BROKER_FEE = _setting("LPSTORE_BROKER_FEE", 0.015)

# How required items (tags, base modules, etc.) are priced:
#   "sell" = bought instantly from Jita sell orders (conservative, default)
#   "buy"  = bought patiently with your own buy orders at the top Jita buy price
LPSTORE_REQUIRED_ITEMS_PRICE = _setting("LPSTORE_REQUIRED_ITEMS_PRICE", "sell")

# Market history window used for the volume figures.
LPSTORE_HISTORY_DAYS = _setting("LPSTORE_HISTORY_DAYS", 7)
# Throttle for the market history route (one request per type).
LPSTORE_HISTORY_REQUESTS_PER_SECOND = _setting("LPSTORE_HISTORY_REQUESTS_PER_SECOND", 5)
LPSTORE_HISTORY_CHUNK_SIZE = _setting("LPSTORE_HISTORY_CHUNK_SIZE", 100)

# Parallel workers for paged / per-item ESI fetches.
LPSTORE_FETCH_WORKERS = _setting("LPSTORE_FETCH_WORKERS", 4)

# Most rows the offer table will render in one page view.
LPSTORE_MAX_ROWS = _setting("LPSTORE_MAX_ROWS", 2000)
