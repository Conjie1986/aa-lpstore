"""Data refresh steps. Each one can run from a Celery task or the management command."""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time as dtime, timedelta, timezone as dt_timezone
from typing import Iterable, List, Optional, Set

from django.db import connection, transaction
from django.utils import timezone

from . import app_settings
from .calculations import Quote, aggregate_orders, required_items_cost, summarise_history, value_offer
from .esi import EsiClient, RateLimiter
from .models import (
    EveGroup,
    EveType,
    LpCorporation,
    LpOffer,
    LpOfferRequiredItem,
    LpOfferValuation,
    MarketStat,
)

logger = logging.getLogger(__name__)


def _upsert(rows, update_fields):
    """Insert or update MarketStat rows. MySQL does not accept unique_fields for upserts."""
    kwargs = {"batch_size": 1000, "update_conflicts": True, "update_fields": update_fields}
    if connection.features.supports_update_conflicts_with_target:
        kwargs["unique_fields"] = ["type_id"]
    MarketStat.objects.bulk_create(rows, **kwargs)


def _pmap(func, items, workers=None):
    workers = workers or app_settings.LPSTORE_FETCH_WORKERS
    items = list(items)
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(pool.map(func, items))


# ------------------------------------------------------------------ LP stores
def sync_lp_stores(client: Optional[EsiClient] = None) -> dict:
    """Fetch the offers of every NPC corporation and store those that have an LP store."""
    client = client or EsiClient()
    corp_ids = client.npc_corporation_ids()
    logger.info("Checking %s NPC corporations for LP stores", len(corp_ids))

    results = _pmap(lambda cid: (cid, client.loyalty_offers(cid)), corp_ids)
    with_store = {cid: offers for cid, offers in results if offers}
    if not with_store:
        # Never wipe stored data because ESI answered with nothing.
        logger.warning("ESI returned no LP offers for any corporation; keeping stored data")
        return {"stores": 0, "offers": 0, "removed": 0}

    known = {c.corporation_id: c for c in LpCorporation.objects.all()}
    missing_names = [cid for cid in with_store if cid not in known or not known[cid].name]
    for cid, info in _pmap(lambda cid: (cid, client.corporation(cid)), missing_names):
        corp = known.get(cid) or LpCorporation(corporation_id=cid)
        corp.name = info.get("name", "") or str(cid)
        corp.faction_id = info.get("faction_id")
        corp.save()
        known[cid] = corp

    now = timezone.now()
    offers_total = 0
    for cid, offers in with_store.items():
        _store_offers(known[cid], offers, now)
        offers_total += len(offers)

    removed, _ = LpCorporation.objects.exclude(corporation_id__in=list(with_store)).delete()
    logger.info("Stored %s offers from %s LP stores", offers_total, len(with_store))
    return {"stores": len(with_store), "offers": offers_total, "removed": removed}


@transaction.atomic
def _store_offers(corp: LpCorporation, offers: List[dict], now) -> None:
    existing = {o.offer_id: o for o in corp.offers.all()}
    seen = set()
    to_create, to_update = [], []
    for data in offers:
        offer_id = data["offer_id"]
        seen.add(offer_id)
        fields = {
            "type_id": data["type_id"],
            "quantity": data["quantity"],
            "lp_cost": data["lp_cost"],
            "isk_cost": data["isk_cost"],
            "ak_cost": data.get("ak_cost") or 0,
        }
        offer = existing.get(offer_id)
        if offer is None:
            to_create.append(LpOffer(corporation=corp, offer_id=offer_id, **fields))
        else:
            for key, value in fields.items():
                setattr(offer, key, value)
            to_update.append(offer)

    LpOffer.objects.bulk_create(to_create)
    if to_update:
        LpOffer.objects.bulk_update(to_update, ["type_id", "quantity", "lp_cost", "isk_cost", "ak_cost"])
    stale = [oid for oid in existing if oid not in seen]
    if stale:
        corp.offers.filter(offer_id__in=stale).delete()

    by_offer_id = {o.offer_id: o.pk for o in corp.offers.all()}
    LpOfferRequiredItem.objects.filter(offer__corporation=corp).delete()
    LpOfferRequiredItem.objects.bulk_create(
        [
            LpOfferRequiredItem(offer_id=by_offer_id[data["offer_id"]], type_id=item["type_id"], quantity=item["quantity"])
            for data in offers
            for item in data.get("required_items") or []
        ]
    )
    corp.offer_count = len(offers)
    corp.offers_updated_at = now
    corp.save(update_fields=["offer_count", "offers_updated_at"])


# ---------------------------------------------------------------------- types
def relevant_type_ids() -> Set[int]:
    products = set(LpOffer.objects.values_list("type_id", flat=True))
    required = set(LpOfferRequiredItem.objects.values_list("type_id", flat=True))
    return products | required


def sync_types(client: Optional[EsiClient] = None, type_ids: Optional[Iterable[int]] = None) -> int:
    """Fetch names, groups and market flags for types we have not seen yet."""
    client = client or EsiClient()
    wanted = set(type_ids) if type_ids is not None else relevant_type_ids()
    missing = wanted - set(EveType.objects.filter(type_id__in=wanted).values_list("type_id", flat=True))
    if not missing:
        return 0
    logger.info("Fetching %s new types", len(missing))
    infos = [info for info in _pmap(client.type_info, sorted(missing)) if info]

    group_ids = {i["group_id"] for i in infos if i.get("group_id")}
    known_groups = set(EveGroup.objects.filter(group_id__in=group_ids).values_list("group_id", flat=True))
    for info in _pmap(client.group_info, sorted(group_ids - known_groups)):
        if info:
            EveGroup.objects.update_or_create(
                group_id=info["group_id"],
                defaults={"name": info.get("name", ""), "category_id": info.get("category_id")},
            )
    categories = dict(EveGroup.objects.filter(group_id__in=group_ids).values_list("group_id", "category_id"))

    EveType.objects.bulk_create(
        [
            EveType(
                type_id=i["type_id"],
                name=i.get("name", str(i["type_id"])),
                group_id=i.get("group_id"),
                category_id=categories.get(i.get("group_id")),
                market_group_id=i.get("market_group_id"),
                published=i.get("published", True),
                packaged_volume=i.get("packaged_volume"),
            )
            for i in infos
        ],
        ignore_conflicts=True,
    )
    return len(infos)


def market_type_ids(products_only: bool = False) -> Set[int]:
    ids = set(LpOffer.objects.values_list("type_id", flat=True))
    if not products_only:
        ids |= set(LpOfferRequiredItem.objects.values_list("type_id", flat=True))
    return set(EveType.objects.filter(type_id__in=ids, market_group_id__isnull=False).values_list("type_id", flat=True))


# --------------------------------------------------------------- order book
def sync_orders(client: Optional[EsiClient] = None) -> int:
    """Read the whole regional order book once and keep the best Jita prices for our types."""
    client = client or EsiClient()
    wanted = market_type_ids()
    region = app_settings.LPSTORE_MARKET_REGION_ID
    station = app_settings.LPSTORE_MARKET_STATION_ID
    orders = client.region_orders(region, workers=app_settings.LPSTORE_FETCH_WORKERS)
    stats = aggregate_orders(orders, station, wanted)
    now = timezone.now()

    rows = []
    for type_id in wanted:
        s = stats.get(type_id, {})
        rows.append(
            MarketStat(
                type_id=type_id,
                sell_min=s.get("sell_min"),
                sell_volume=s.get("sell_volume", 0),
                buy_max=s.get("buy_max"),
                buy_volume=s.get("buy_volume", 0),
                orders_updated_at=now,
            )
        )
    _upsert(rows, ["sell_min", "sell_volume", "buy_max", "buy_volume", "orders_updated_at"])
    logger.info("Updated Jita prices for %s types (%s with orders)", len(rows), len(stats))
    return len(rows)


# ------------------------------------------------------------ market history
def last_history_rollover(now: Optional[datetime] = None) -> datetime:
    """ESI publishes the previous day's history after downtime; treat 11:30 UTC as the rollover."""
    now = now or timezone.now()
    today = now.astimezone(dt_timezone.utc).date()
    rollover = datetime.combine(today, dtime(11, 30), tzinfo=dt_timezone.utc)
    return rollover if now >= rollover else rollover - timedelta(days=1)


def history_type_ids_due() -> List[int]:
    """Product types whose volume figures are older than the last daily rollover."""
    products = market_type_ids(products_only=True)
    fresh = set(
        MarketStat.objects.filter(
            type_id__in=products, history_updated_at__gte=last_history_rollover()
        ).values_list("type_id", flat=True)
    )
    return sorted(products - fresh)


def sync_history(type_ids: Iterable[int], client: Optional[EsiClient] = None) -> int:
    client = client or EsiClient()
    region = app_settings.LPSTORE_MARKET_REGION_ID
    limiter = RateLimiter(app_settings.LPSTORE_HISTORY_REQUESTS_PER_SECOND)
    since = timezone.now().astimezone(dt_timezone.utc).date() - timedelta(days=app_settings.LPSTORE_HISTORY_DAYS)

    def fetch(type_id):
        limiter.wait()
        return type_id, summarise_history(client.market_history(region, type_id), since)

    now = timezone.now()
    rows = [
        MarketStat(
            type_id=type_id,
            volume_7d=s["volume"],
            isk_volume_7d=s["isk_volume"],
            avg_price_7d=s["avg_price"],
            trade_days_7d=s["trade_days"],
            history_updated_at=now,
        )
        for type_id, s in _pmap(fetch, list(type_ids))
    ]
    _upsert(rows, ["volume_7d", "isk_volume_7d", "avg_price_7d", "trade_days_7d", "history_updated_at"])
    return len(rows)


# ---------------------------------------------------------------- valuation
def compute_valuations() -> int:
    """Rebuild the valuation table from stored offers, types and market stats."""
    types = {t.type_id: t for t in EveType.objects.all()}
    stats = {s.type_id: s for s in MarketStat.objects.all()}
    quotes = {tid: Quote(s.sell_min, s.buy_max) for tid, s in stats.items()}
    corps = dict(LpCorporation.objects.values_list("corporation_id", "name"))
    basis = app_settings.LPSTORE_REQUIRED_ITEMS_PRICE
    now = timezone.now()

    required = {}
    for offer_id, type_id, qty in LpOfferRequiredItem.objects.values_list("offer_id", "type_id", "quantity"):
        required.setdefault(offer_id, []).append((type_id, qty))

    rows = []
    for offer in LpOffer.objects.all().iterator(chunk_size=2000):
        etype = types.get(offer.type_id)
        stat = stats.get(offer.type_id)
        req_cost, _ = required_items_cost(required.get(offer.pk, []), quotes, basis)
        volume = stat.volume_7d if stat else None
        value = value_offer(
            quantity=offer.quantity,
            lp_cost=offer.lp_cost,
            isk_cost=offer.isk_cost,
            product=quotes.get(offer.type_id),
            req_cost=req_cost,
            sales_tax=app_settings.LPSTORE_SALES_TAX,
            broker_fee=app_settings.LPSTORE_BROKER_FEE,
            volume_window=volume,
            window_days=app_settings.LPSTORE_HISTORY_DAYS,
        )
        rows.append(
            LpOfferValuation(
                offer_id=offer.pk,
                corporation_id=offer.corporation_id,
                corporation_name=corps.get(offer.corporation_id, str(offer.corporation_id)),
                type_id=offer.type_id,
                item_name=etype.name if etype else str(offer.type_id),
                quantity=offer.quantity,
                lp_cost=offer.lp_cost,
                isk_cost=offer.isk_cost,
                is_blueprint=bool(etype and etype.is_blueprint),
                on_market=bool(etype and etype.on_market),
                missing_prices=value.missing_prices,
                required_items_cost=value.required_items_cost,
                product_sell_min=stat.sell_min if stat else None,
                product_buy_max=stat.buy_max if stat else None,
                revenue_sell=value.revenue_sell,
                revenue_buy=value.revenue_buy,
                profit_sell=value.profit_sell,
                profit_buy=value.profit_buy,
                isk_per_lp_sell=value.isk_per_lp_sell,
                isk_per_lp_buy=value.isk_per_lp_buy,
                volume_7d=volume,
                isk_volume_7d=stat.isk_volume_7d if stat else None,
                avg_daily_volume=value.avg_daily_volume,
                days_to_sell=value.days_to_sell,
                computed_at=now,
            )
        )

    with transaction.atomic():
        LpOfferValuation.objects.all().delete()
        LpOfferValuation.objects.bulk_create(rows, batch_size=1000)
    logger.info("Computed valuations for %s offers", len(rows))
    return len(rows)


def full_refresh(client: Optional[EsiClient] = None, with_history: bool = True) -> dict:
    client = client or EsiClient()
    result = sync_lp_stores(client)
    result["types"] = sync_types(client)
    result["prices"] = sync_orders(client)
    if with_history:
        result["history"] = sync_history(history_type_ids_due(), client)
    result["valuations"] = compute_valuations()
    return result
