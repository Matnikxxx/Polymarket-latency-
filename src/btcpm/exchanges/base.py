"""Shared exchange helpers: REST with failover/rate-limit handling, L2 book, kline schema."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

KLINE_COLUMNS = ["ts", "open", "high", "low", "close", "volume", "source"]
INTERVAL_NAMES = {1: "1s", 60: "1m", 300: "5m", 900: "15m", 3600: "1h"}


class RestError(RuntimeError):
    pass


async def get_json(client: httpx.AsyncClient, bases: list[str], path: str, params: dict | None = None,
                   retries: int = 4) -> Any:
    """GET with base-URL failover, 429/5xx backoff (honours Retry-After)."""
    last: Exception | None = None
    for attempt in range(retries):
        for base in bases:
            try:
                r = await client.get(base + path, params=params, timeout=15)
                if r.status_code == 429 or r.status_code >= 500:
                    wait = float(r.headers.get("Retry-After", 2 ** attempt))
                    last = RestError(f"{r.status_code} {base}{path}")
                    await asyncio.sleep(min(wait, 30))
                    continue
                if r.status_code in (403, 451):   # geo / WAF block -> try next base
                    last = RestError(f"{r.status_code} blocked {base}{path}")
                    continue
                r.raise_for_status()
                return r.json()
            except (httpx.HTTPError, ValueError) as e:
                last = e
        await asyncio.sleep(min(2 ** attempt, 10))
    raise RestError(f"GET {path} failed: {last}")


async def probe_time(client: httpx.AsyncClient, bases: list[str], path: str, extract) -> tuple[float, float, float]:
    """Returns (server_ts, t_send, t_recv) for clock-skew estimation."""
    t0 = time.time()
    data = await get_json(client, bases, path, retries=2)
    t1 = time.time()
    return extract(data), t0, t1


def infer_aggressor(price: float, bid: float, ask: float, fallback: str | None) -> str | None:
    """Aggressor side from trade price vs prevailing BBO (Lee-Ready style quote rule)."""
    if bid > 0 and ask > 0:
        if price >= ask:
            return "buy"
        if price <= bid:
            return "sell"
        mid = (bid + ask) / 2
        if price > mid:
            return "buy"
        if price < mid:
            return "sell"
    return fallback


class L2Book:
    """Price-level book with incremental best-price tracking."""

    def __init__(self) -> None:
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}
        self._bb: float | None = None
        self._ba: float | None = None

    def clear(self) -> None:
        self.bids.clear(); self.asks.clear(); self._bb = self._ba = None

    def set(self, side: str, price: float, qty: float) -> None:
        book = self.bids if side == "bid" else self.asks
        if qty <= 0:
            book.pop(price, None)
            if side == "bid" and price == self._bb:
                self._bb = max(book) if book else None
            elif side == "ask" and price == self._ba:
                self._ba = min(book) if book else None
        else:
            book[price] = qty
            if side == "bid" and (self._bb is None or price > self._bb):
                self._bb = price
            elif side == "ask" and (self._ba is None or price < self._ba):
                self._ba = price

    def best(self) -> tuple[float, float, float, float]:
        bb, ba = self._bb, self._ba
        return (bb or 0.0, self.bids.get(bb, 0.0) if bb else 0.0, ba or 0.0, self.asks.get(ba, 0.0) if ba else 0.0)
