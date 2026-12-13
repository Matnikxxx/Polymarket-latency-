"""Deterministic SYNTHETIC event streams for tests only (never used as research data).

Scenario: five venues random-walk around 100 000; at `jump_t` BTC moves by `jump_bps`
(leader first, others after `lag_s`), Chainlink follows after `cl_lag_s`, the
Polymarket book reprices after `pm_lag_s`.
"""
from __future__ import annotations

import math
import random

from btcpm.events import BookEvent, MarketEvent, RefTick, Tick
from btcpm.polymarket.market_discovery import Market

VENUES = ["binance", "coinbase", "okx", "bybit", "kraken"]


def make_market(start: float, duration: str = "15m", ptb: float = 100_000.0) -> Market:
    n = {"5m": 300, "15m": 900, "1h": 3600}[duration]
    return Market(slug=f"btc-updown-{duration}-{int(start)}", duration=duration, start_ts=start, end_ts=start + n,
                  up_token=f"UP{int(start)}", down_token=f"DN{int(start)}", resolution_source="chainlink",
                  price_to_beat=ptb, price_to_beat_type="official", active=True, accepting_orders=True, found=True)


def book(token: str, t: float, bid: float, ask: float, size: float = 500.0) -> BookEvent:
    return BookEvent(token, "snapshot", t, t, [(round(bid, 2), size), (round(bid - 0.01, 2), size)],
                     [(round(ask, 2), size), (round(ask + 0.01, 2), size)])


def scenario(t0: float = 1_800_000_000.0, jump_t: float = 120.0, jump_bps: float = 15.0, lag_s: float = 0.15,
             cl_lag_s: float = 1.0, pm_lag_s: float = 2.0, revert: bool = False, seed: int = 1,
             total_s: float = 200.0, pm_reprice_to: float | None = None, duration: str = "15m") -> list:
    rng = random.Random(seed)
    m = make_market(t0, duration)
    ev: list = [MarketEvent(m, t0 - 1)]
    px = 100_000.0
    jumped = False
    dt = 0.1
    pm_up = 0.5
    cl_last = -1.0
    n = int(total_s / dt)
    for i in range(n):
        t = t0 + i * dt
        px *= math.exp(rng.gauss(0, 0.2e-4))
        if not jumped and t - t0 >= jump_t:
            px *= math.exp(jump_bps / 1e4)
            jumped = True
        if revert and jumped and t - t0 >= jump_t + 5:
            px *= math.exp(-jump_bps / 1e4)
            revert = False
        for k, v in enumerate(VENUES):
            lag = 0 if k == 0 else lag_s
            seen = px if not (jumped and t - t0 < jump_t + lag) else px / math.exp(jump_bps / 1e4)
            off = 1.0 + (0.0003 if v in ("binance", "okx", "bybit") else 0)   # USDT basis
            p = seen * off
            ev.append(Tick(v, "bbo", t + 0.001 * k, t - 0.02, bid=p - 0.5, ask=p + 0.5, bid_qty=1.0, ask_qty=1.0))
            if i % 3 == 0:
                ev.append(Tick(v, "trade", t + 0.001 * k + 0.0005, t - 0.02, price=p + 0.5, qty=0.01, side="buy"))
        if t - cl_last >= 1.0:
            cl_last = t
            seen_cl = px if not (jumped and t - t0 < jump_t + cl_lag_s) else px / math.exp(jump_bps / 1e4)
            ev.append(RefTick("chainlink", seen_cl, t - 0.3, t, "official"))
        if i % 10 == 0:
            if jumped and t - t0 >= jump_t + pm_lag_s:
                pm_up = pm_reprice_to if pm_reprice_to is not None else 0.5 + 0.35 * (1 if jump_bps > 0 else -1)
            ev.append(book(m.up_token, t + 0.005, pm_up - 0.01, pm_up + 0.01))
            ev.append(book(m.down_token, t + 0.006, 1 - pm_up - 0.01, 1 - pm_up + 0.01))
    ev.sort(key=lambda e: e.recv_ts)
    return ev
