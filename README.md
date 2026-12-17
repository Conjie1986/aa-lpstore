# LP Store Analyzer for Alliance Auth

Ranks every offer in every NPC loyalty point store by ISK per LP, priced against Jita,
with the item's market volume over the last 7 days next to it.

- **All LP stores**: every NPC corporation from ESI `/corporations/npccorps` is checked; those with offers are kept.
- **Both sides of Jita**: each offer gets ISK/LP for selling into the highest Jita buy order (instant, sales tax only)
  and for listing at the lowest Jita sell price (patient, sales tax + broker fee).
  Required items (tags, base modules, etc.) are costed at Jita sell by default.
- **7-day volume**: units and ISK traded, average price, days with trades, and how many days of average
  volume one redemption would take to sell.
- **Pages**: an offer table with filters (store, item, minimum volume, max days to sell, minimum ISK/LP),
  a "Best store" page showing the top liquid offer per corporation, and an offer page with the required item breakdown
  and the same item in other stores.

Prices come from the regional order book, only counting orders in Jita IV - Moon 4 - Caldari Navy Assembly Plant.
Volume comes from ESI market history, which is per region (The Forge), not per station.

## Install

In your Alliance Auth virtual environment:

```bash
pip install /path/to/aa-lpstore      # or the built wheel / a git URL once you push it
```

Add to `INSTALLED_APPS` in `myauth/settings/local.py`:

```python
INSTALLED_APPS += ["lpstore"]
```

Add the schedule to `local.py`:

```python
from celery.schedules import crontab

CELERYBEAT_SCHEDULE["lpstore_update_lp_stores"] = {
    "task": "lpstore.tasks.update_lp_stores",
    "schedule": crontab(minute=20, hour=12),          # daily, after downtime
}
CELERYBEAT_SCHEDULE["lpstore_update_market_history"] = {
    "task": "lpstore.tasks.update_market_history",
    "schedule": crontab(minute=40, hour=12),          # daily, once yesterday's history is published
}
CELERYBEAT_SCHEDULE["lpstore_update_market_orders"] = {
    "task": "lpstore.tasks.update_market_orders",
    "schedule": crontab(minute=7),                    # hourly
}

# ESI asks for a User-Agent that identifies you.
LPSTORE_USER_AGENT = "aa-lpstore (auth.example.com; contact: YourCharacterName / you@example.com)"
```

Then:

```bash
python manage.py migrate lpstore
python manage.py lpstore_refresh        # first fill; takes several minutes (see below)
```

Restart your AA services (gunicorn, workers, beat). Give the **`lpstore | general | Can access the LP Store Analyzer`**
permission to the states or groups that should see it. The menu item is hidden for everyone else.

`lpstore_refresh` options: `--skip-history` (skip the slow volume fetch; the daily task fills it later),
`--prices-only` (only Jita prices and revaluation).

## How the numbers are worked out

For one redemption of an offer giving `qty` items for `LP` loyalty points, `ISK` and required items:

```
cost            = ISK + Σ(required qty × Jita price of required item)
revenue (buy)   = qty × highest Jita buy  × (1 − sales tax)
revenue (sell)  = qty × lowest Jita sell  × (1 − sales tax − broker fee)
ISK/LP          = (revenue − cost) / LP
days to sell    = qty ÷ (7-day volume ÷ 7)
```

Blueprint copies are flagged and hidden by default: they cannot be sold on the market, so their value depends on
what you build from them. Offers whose product or required items have no Jita orders are hidden unless you tick
"Include offers without prices".

Things the table cannot see: one bait buy order can lift "Jita buy", and a thin sell side can make "Jita sell"
look better than it is. Check the order depth on the offer page (units listed / wanted) and the volume before you
commit a large LP balance.

## Settings

All optional, in `local.py`:

| Setting | Default | Meaning |
|---|---|---|
| `LPSTORE_USER_AGENT` | generic | Sent to ESI. Put your site and contact in it. |
| `LPSTORE_SALES_TAX` | `0.03375` | Sales tax (Accounting V). |
| `LPSTORE_BROKER_FEE` | `0.015` | Broker fee (Broker Relations V, no standings). |
| `LPSTORE_REQUIRED_ITEMS_PRICE` | `"sell"` | Price required items at Jita `"sell"` or `"buy"`. |
| `LPSTORE_HISTORY_DAYS` | `7` | Volume window in days. |
| `LPSTORE_MARKET_REGION_ID` | `10000002` | Region for orders and history (The Forge). |
| `LPSTORE_MARKET_STATION_ID` | `60003760` | Station whose orders count (Jita 4-4). |
| `LPSTORE_HISTORY_REQUESTS_PER_SECOND` | `5` | Throttle for the per-item history route. |
| `LPSTORE_HISTORY_CHUNK_SIZE` | `100` | Items per history task; chunks run one after another. |
| `LPSTORE_FETCH_WORKERS` | `4` | Parallel requests for order pages, stores and types. |
| `LPSTORE_ESI_COMPATIBILITY_DATE` | `2025-12-16` | ESI `X-Compatibility-Date`. |
| `LPSTORE_MAX_ROWS` | `2000` | Most rows the offer table renders. |

## ESI usage

All routes are public; no tokens or scopes are needed.

| Data | Route | How often |
|---|---|---|
| NPC corporations | `GET /corporations/npccorps` | daily |
| LP offers | `GET /loyalty/stores/{corporation_id}/offers` | daily, one call per NPC corp |
| Corp names, types, groups | `/corporations/{id}`, `/universe/types/{id}`, `/universe/groups/{id}` | once, cached in the database |
| Jita prices | `GET /markets/10000002/orders?order_type=all` (all pages) | hourly |
| 7-day volume | `GET /markets/10000002/history?type_id=…` | daily, one call per tradable LP product |

Reading the whole Forge order book once is far cheaper on the `market-order` rate-limit group than asking per item.
The client sends `X-Compatibility-Date` and your User-Agent, waits on `Retry-After` for 420/429, retries 5xx,
and pauses when `X-Ratelimit-Remaining` or `X-ESI-Error-Limit-Remain` runs low.

The first history fill makes one request per tradable LP product (a few thousand) at 5 per second, so expect
roughly 10–15 minutes. After that, only items not yet refreshed since the daily rollover are fetched.

## Tests

```bash
pip install "django>=5.2,<6" "celery>=5.6,<6" requests
DJANGO_SETTINGS_MODULE=testauth.settings python -m django test lpstore
```

`testauth/` holds minimal settings and stand-in base templates, so the tests run without a full Alliance Auth install.
