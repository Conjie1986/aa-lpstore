"""Pure profit maths for LP offers. No Django or network access, so it is easy to test."""

from dataclasses import dataclass
from datetime import date
from typing import Iterable, Mapping, Optional, Tuple


@dataclass(frozen=True)
class Quote:
    """Best prices at the hub for one type."""

    sell_min: Optional[float] = None
    buy_max: Optional[float] = None


@dataclass(frozen=True)
class OfferValue:
    required_items_cost: Optional[float]
    missing_prices: bool
    revenue_sell: Optional[float]
    revenue_buy: Optional[float]
    profit_sell: Optional[float]
    profit_buy: Optional[float]
    isk_per_lp_sell: Optional[float]
    isk_per_lp_buy: Optional[float]
    avg_daily_volume: Optional[float]
    days_to_sell: Optional[float]


def required_items_cost(
    items: Iterable[Tuple[int, int]], quotes: Mapping[int, Quote], basis: str = "sell"
) -> Tuple[Optional[float], bool]:
    """Cost of the items an offer asks for.

    Returns (cost, missing). Cost is None when any item has no price on the chosen basis.
    """
    total = 0.0
    for type_id, quantity in items:
        quote = quotes.get(type_id)
        price = None
        if quote is not None:
            price = quote.sell_min if basis == "sell" else quote.buy_max
        if price is None:
            return None, True
        total += price * quantity
    return total, False


def value_offer(
    *,
    quantity: int,
    lp_cost: int,
    isk_cost: int,
    product: Optional[Quote],
    req_cost: Optional[float],
    sales_tax: float,
    broker_fee: float,
    volume_window: Optional[int] = None,
    window_days: int = 7,
) -> OfferValue:
    """Profit for one redemption of an offer, both ways of selling the product.

    sell: list at the lowest Jita sell price, paying sales tax and broker fee.
    buy:  sell straight into the highest Jita buy order, paying sales tax only.
    """
    product = product or Quote()
    missing = req_cost is None or (product.sell_min is None and product.buy_max is None)

    revenue_sell = revenue_buy = None
    if product.sell_min is not None:
        revenue_sell = quantity * product.sell_min * (1.0 - sales_tax - broker_fee)
    if product.buy_max is not None:
        revenue_buy = quantity * product.buy_max * (1.0 - sales_tax)

    def _profit(revenue):
        if revenue is None or req_cost is None:
            return None
        return revenue - isk_cost - req_cost

    profit_sell = _profit(revenue_sell)
    profit_buy = _profit(revenue_buy)

    def _per_lp(profit):
        if profit is None or not lp_cost:
            return None
        return profit / lp_cost

    avg_daily = None
    days_to_sell = None
    if volume_window is not None and window_days > 0:
        avg_daily = volume_window / window_days
        if avg_daily > 0:
            days_to_sell = quantity / avg_daily

    return OfferValue(
        required_items_cost=req_cost,
        missing_prices=missing,
        revenue_sell=revenue_sell,
        revenue_buy=revenue_buy,
        profit_sell=profit_sell,
        profit_buy=profit_buy,
        isk_per_lp_sell=_per_lp(profit_sell),
        isk_per_lp_buy=_per_lp(profit_buy),
        avg_daily_volume=avg_daily,
        days_to_sell=days_to_sell,
    )


def summarise_history(entries: Iterable[Mapping], since_date) -> dict:
    """Total the ESI market history rows dated on or after since_date (a datetime.date)."""
    volume = 0
    isk = 0.0
    days = 0
    for row in entries:
        row_date = row["date"]
        if isinstance(row_date, str):
            row_date = date.fromisoformat(row_date[:10])
        if row_date < since_date:
            continue
        vol = int(row.get("volume") or 0)
        volume += vol
        isk += vol * float(row.get("average") or 0.0)
        if vol:
            days += 1
    return {
        "volume": volume,
        "isk_volume": isk,
        "avg_price": (isk / volume) if volume else None,
        "trade_days": days,
    }


def aggregate_orders(orders: Iterable[Mapping], station_id: int, type_ids=None) -> dict:
    """Best sell / buy prices and order volume at one station, per type.

    Only orders located in the station count, buy orders included, which matches
    what you can sell into while docked there.
    """
    result: dict = {}
    for order in orders:
        if order["location_id"] != station_id:
            continue
        type_id = order["type_id"]
        if type_ids is not None and type_id not in type_ids:
            continue
        stat = result.setdefault(type_id, {"sell_min": None, "sell_volume": 0, "buy_max": None, "buy_volume": 0})
        price = order["price"]
        remain = order["volume_remain"]
        if order["is_buy_order"]:
            stat["buy_volume"] += remain
            if stat["buy_max"] is None or price > stat["buy_max"]:
                stat["buy_max"] = price
        else:
            stat["sell_volume"] += remain
            if stat["sell_min"] is None or price < stat["sell_min"]:
                stat["sell_min"] = price
    return result
