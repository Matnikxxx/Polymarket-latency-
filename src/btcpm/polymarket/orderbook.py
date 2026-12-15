"""Polymarket outcome-token order book with executable-price calculations.

Executable prices walk real book levels; the midpoint or last trade is never used
as a fill price.
"""
from __future__ import annotations

from ..events import BookEvent


class OutcomeBook:
    def __init__(self, asset_id: str) -> None:
        self.asset_id = asset_id
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}
        self.last_update = 0.0       # local recv time
        self.server_lag: float | None = None
        self.server_ts: float | None = None
        self.last_trade: tuple[float, float, float] | None = None   # (price, size, recv_ts)
        self.tick_size = 0.01
        self.initialized = False

    def apply(self, ev: BookEvent) -> bool:
        """Returns True if top of book changed."""
        before = (self.best_bid(), self.best_ask())
        if ev.kind == "snapshot":
            self.bids = {p: s for p, s in ev.bids if s > 0}
            self.asks = {p: s for p, s in ev.asks if s > 0}
            self.initialized = True
        elif ev.kind == "delta":
            for side, p, s in ev.changes:
                book = self.bids if side == "BUY" else self.asks
                if s <= 0:
                    book.pop(p, None)
                else:
                    book[p] = s
        elif ev.kind == "trade":
            self.last_trade = (ev.trade_price, ev.trade_size, ev.recv_ts)
        elif ev.kind == "tick_size" and ev.tick_size:
            self.tick_size = ev.tick_size
        self.last_update = ev.recv_ts
        if ev.ts:
            self.server_ts = ev.ts
            self.server_lag = ev.recv_ts - ev.ts     # receipt minus server time of the latest timestamped update
        return before != (self.best_bid(), self.best_ask())

    def best_bid(self) -> float | None:
        return max(self.bids) if self.bids else None

    def best_ask(self) -> float | None:
        return min(self.asks) if self.asks else None

    def mid(self) -> float | None:
        b, a = self.best_bid(), self.best_ask()
        return (a + b) / 2 if a is not None and b is not None else None

    def spread(self) -> float | None:
        b, a = self.best_bid(), self.best_ask()
        return a - b if a is not None and b is not None else None

    def levels(self, side: str) -> list[tuple[float, float]]:
        """side 'ask' -> ascending asks (what a buyer takes); 'bid' -> descending bids."""
        if side == "ask":
            return sorted(self.asks.items())
        return sorted(self.bids.items(), reverse=True)

    def sweep(self, side: str, shares: float, limit: float | None = None) -> tuple[float, float]:
        """Walk the book. Returns (filled_shares, avg_price). side='buy' takes asks, 'sell' hits bids."""
        lv = self.levels("ask" if side == "buy" else "bid")
        filled = cost = 0.0
        for p, s in lv:
            if limit is not None and ((side == "buy" and p > limit + 1e-12) or (side == "sell" and p < limit - 1e-12)):
                break
            q = min(s, shares - filled)
            filled += q
            cost += q * p
            if filled >= shares - 1e-12:
                break
        return filled, (cost / filled if filled else 0.0)

    def depth_usd(self, side: str, band: float) -> float:
        """USD notional available within `band` of the best price on the side a taker would hit."""
        if side == "buy":
            a = self.best_ask()
            return 0.0 if a is None else sum(p * s for p, s in self.asks.items() if p <= a + band)
        b = self.best_bid()
        return 0.0 if b is None else sum(p * s for p, s in self.bids.items() if p >= b - band)

    def snapshot(self, depth: int = 10) -> dict:
        return {"bids": self.levels("bid")[:depth], "asks": self.levels("ask")[:depth],
                "best_bid": self.best_bid(), "best_ask": self.best_ask(), "last_update": self.last_update}
