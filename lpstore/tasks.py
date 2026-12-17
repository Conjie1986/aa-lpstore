import logging

from celery import chain, shared_task

from . import app_settings, services

try:  # Alliance Auth ships a celery-once base class that stops duplicate runs.
    from allianceauth.services.tasks import QueueOnce
except ImportError:  # pragma: no cover - only outside Alliance Auth (tests)
    from celery import Task as QueueOnce

logger = logging.getLogger(__name__)

ONCE = {"graceful": True}


@shared_task(base=QueueOnce, once=ONCE, time_limit=3600)
def update_lp_stores():
    """Daily: refresh every NPC LP store and any new item types, then revalue."""
    result = services.sync_lp_stores()
    result["types"] = services.sync_types()
    compute_valuations.delay()
    logger.info("LP store refresh: %s", result)
    return result


@shared_task(base=QueueOnce, once=ONCE, time_limit=1800)
def update_market_orders():
    """Hourly: Jita best buy/sell prices from the regional order book, then revalue."""
    count = services.sync_orders()
    services.compute_valuations()
    return count


@shared_task(base=QueueOnce, once=ONCE)
def update_market_history():
    """Daily after downtime: queue the 7-day volume refresh in small sequential chunks."""
    due = services.history_type_ids_due()
    if not due:
        return 0
    size = max(1, app_settings.LPSTORE_HISTORY_CHUNK_SIZE)
    chunks = [due[i : i + size] for i in range(0, len(due), size)]
    # A chain runs the chunks one after another, so the request rate stays at the configured limit.
    chain(*[update_market_history_chunk.si(c) for c in chunks], compute_valuations.si()).delay()
    logger.info("Queued market history for %s types in %s chunks", len(due), len(chunks))
    return len(due)


@shared_task(time_limit=900)
def update_market_history_chunk(type_ids):
    return services.sync_history(type_ids)


@shared_task(base=QueueOnce, once=ONCE, time_limit=600)
def compute_valuations():
    return services.compute_valuations()
