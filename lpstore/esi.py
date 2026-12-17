"""A small ESI client for the public routes this app needs.

It talks to ESI directly with requests rather than through django-esi, so the app only
depends on routes, not on a client library's generated API. It sends the compatibility
date and User-Agent ESI asks for, and backs off on the rate-limit and error-limit headers.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Iterator, List, Optional, Tuple

import requests

from . import app_settings

logger = logging.getLogger(__name__)


class EsiError(Exception):
    pass


class RateLimiter:
    """Thread-safe minimum interval between calls."""

    def __init__(self, per_second: float):
        self.interval = 1.0 / per_second if per_second and per_second > 0 else 0.0
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self):
        if not self.interval:
            return
        with self._lock:
            now = time.monotonic()
            if self._next > now:
                time.sleep(self._next - now)
                now = self._next
            self._next = now + self.interval


class EsiClient:
    MAX_ATTEMPTS = 5

    def __init__(self, session: Optional[requests.Session] = None, sleep=time.sleep):
        self.base_url = app_settings.LPSTORE_ESI_BASE_URL.rstrip("/")
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "User-Agent": app_settings.LPSTORE_USER_AGENT,
                "X-Compatibility-Date": app_settings.LPSTORE_ESI_COMPATIBILITY_DATE,
                "Accept": "application/json",
                "Accept-Language": "en",
            }
        )
        self._sleep = sleep
        self._pause_lock = threading.Lock()

    # ---------------------------------------------------------------- core
    def _request(self, method: str, path: str, *, params=None, json=None, ok_missing=False):
        url = f"{self.base_url}{path}"
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            try:
                resp = self.session.request(
                    method, url, params=params, json=json, timeout=app_settings.LPSTORE_REQUEST_TIMEOUT
                )
            except requests.RequestException as exc:
                logger.warning("ESI %s %s failed (%s), attempt %s", method, path, exc, attempt)
                self._sleep(min(2**attempt, 30))
                continue

            self._respect_limits(resp)
            status = resp.status_code

            if status in (420, 429):
                wait = _int(resp.headers.get("Retry-After"), 60)
                logger.warning("ESI rate limited on %s, waiting %ss", path, wait)
                self._sleep(wait)
                continue
            if status >= 500:
                logger.warning("ESI %s on %s, attempt %s", status, path, attempt)
                self._sleep(min(2**attempt, 30))
                continue
            if ok_missing and status in (400, 404):
                return None, resp
            if status >= 400:
                raise EsiError(f"ESI {status} for {method} {path}: {resp.text[:200]}")
            return resp.json(), resp
        raise EsiError(f"ESI gave up on {method} {path} after {self.MAX_ATTEMPTS} attempts")

    def _respect_limits(self, resp):
        headers = resp.headers
        # Legacy error limit: back off before we get blocked.
        err_remain = _int(headers.get("X-ESI-Error-Limit-Remain"), None)
        if err_remain is not None and err_remain < 20:
            reset = _int(headers.get("X-ESI-Error-Limit-Reset"), 60)
            self._pause(reset + 1, f"error limit low ({err_remain} left)")
        # Floating-window rate limit: tokens come back over the window (15 minutes).
        tokens = _int(headers.get("X-Ratelimit-Remaining"), None)
        if tokens is not None and tokens < 40:
            self._pause(60, f"rate-limit group {headers.get('X-Ratelimit-Group')} low ({tokens} tokens left)")

    def _pause(self, seconds, reason):
        with self._pause_lock:
            logger.warning("Pausing ESI calls for %ss: %s", seconds, reason)
            self._sleep(seconds)

    def get(self, path, **kwargs):
        data, _ = self._request("GET", path, **kwargs)
        return data

    # -------------------------------------------------------------- routes
    def npc_corporation_ids(self) -> List[int]:
        return self.get("/corporations/npccorps")

    def corporation(self, corporation_id: int) -> dict:
        return self.get(f"/corporations/{corporation_id}")

    def loyalty_offers(self, corporation_id: int) -> list:
        data, _ = self._request("GET", f"/loyalty/stores/{corporation_id}/offers", ok_missing=True)
        return data or []

    def type_info(self, type_id: int) -> Optional[dict]:
        data, _ = self._request("GET", f"/universe/types/{type_id}", ok_missing=True)
        return data

    def group_info(self, group_id: int) -> Optional[dict]:
        data, _ = self._request("GET", f"/universe/groups/{group_id}", ok_missing=True)
        return data

    def market_history(self, region_id: int, type_id: int) -> list:
        data, _ = self._request(
            "GET", f"/markets/{region_id}/history", params={"type_id": type_id}, ok_missing=True
        )
        return data or []

    def region_orders_page(self, region_id: int, page: int) -> Tuple[list, int]:
        data, resp = self._request(
            "GET", f"/markets/{region_id}/orders", params={"order_type": "all", "page": page}
        )
        return data or [], _int(resp.headers.get("X-Pages"), 1)

    def region_orders(self, region_id: int, workers: int = 4) -> Iterator[dict]:
        """Every order in a region. Page 1 tells us how many pages to fetch."""
        first, pages = self.region_orders_page(region_id, 1)
        yield from first
        if pages <= 1:
            return
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for orders, _ in pool.map(lambda p: self.region_orders_page(region_id, p), range(2, pages + 1)):
                yield from orders


def _int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
