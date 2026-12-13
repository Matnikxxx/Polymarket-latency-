"""Per-exchange state and the normalized composite BTC price.

USDT and USD venues are not assumed equal: each source keeps an EWMA log-basis vs the
cross-venue median, and the composite is the median of basis-adjusted mids. Movement
detection uses each venue's own returns, so the basis never creates fake moves.
"""
from __future__ import annotations

import bisect
import math
import statistics

from ..events import Tick


class Series:
    """Time series with bisect lookup and pruning (times must be non-decreasing)."""
    __slots__ = ("t", "v", "max_age")

    def __init__(self, max_age: float = 300.0) -> None:
        self.t: list[float] = []
        self.v: list[float] = []
        self.max_age = max_age

    def add(self, t: float, v: float) -> None:
        if self.t and t < self.t[-1]:
            t = self.t[-1]           # tolerate tiny receive-order inversions
        self.t.append(t)
        self.v.append(v)
        if len(self.t) > 4096 and t - self.t[2048] > self.max_age:
            cut = bisect.bisect_left(self.t, t - self.max_age)
            del self.t[:cut]
            del self.v[:cut]

    def at(self, t: float) -> float | None:
        """Last value at or before t."""
        i = bisect.bisect_right(self.t, t) - 1
        return self.v[i] if i >= 0 else None

    def last(self) -> float | None:
        return self.v[-1] if self.v else None

    def window(self, t0: float, t1: float) -> tuple[list[float], list[float]]:
        a, b = bisect.bisect_left(self.t, t0), bisect.bisect_right(self.t, t1)
        return self.t[a:b], self.v[a:b]


class ExchangeState:
    def __init__(self, source: str) -> None:
        self.source = source
        self.mid = Series()
        self.bid = self.ask = self.bid_qty = self.ask_qty = 0.0
        self.last_price = 0.0
        self.last_update = 0.0         # local recv time
        self.last_exch_ts: float | None = None
        self.trades = Series()        # signed qty (+buy / -sell) at recv time
        self.trade_px = Series()
        self.basis = 0.0              # EWMA log(mid) - log(cross-venue median)
        self.basis_init = False

    def on_tick(self, t: Tick) -> None:
        now = t.recv_ts
        if t.kind == "bbo" and t.bid > 0 and t.ask > 0 and t.ask >= t.bid:
            self.bid, self.ask, self.bid_qty, self.ask_qty = t.bid, t.ask, t.bid_qty, t.ask_qty
            self.mid.add(now, (t.bid + t.ask) / 2)
        elif t.kind == "trade" and t.price > 0:
            self.last_price = t.price
            self.trades.add(now, t.qty if t.side == "buy" else -t.qty)
            self.trade_px.add(now, t.price)
            if self.bid <= 0:        # venue without BBO yet: use trades as mid proxy
                self.mid.add(now, t.price)
        self.last_update = now
        if t.exch_ts:
            self.last_exch_ts = t.exch_ts

    @property
    def spread_bps(self) -> float | None:
        if self.bid > 0 and self.ask > 0:
            return 1e4 * (self.ask - self.bid) / ((self.ask + self.bid) / 2)
        return None

    def ret_bps(self, now: float, lookback: float) -> float | None:
        a, b = self.mid.at(now - lookback), self.mid.at(now)
        if not a or not b:
            return None
        return 1e4 * math.log(b / a)

    def signed_volume(self, now: float, lookback: float) -> tuple[float, float]:
        _, q = self.trades.window(now - lookback, now)
        buy = sum(x for x in q if x > 0)
        sell = -sum(x for x in q if x < 0)
        return buy, sell


class Composite:
    """Median of basis-adjusted mids across fresh venues."""

    def __init__(self, basis_halflife_s: float = 60.0) -> None:
        self.hl = basis_halflife_s
        self.series = Series(max_age=900)
        self._last_basis_t = 0.0

    def update(self, states: dict[str, ExchangeState], fresh: list[str], now: float) -> float | None:
        mids = {s: states[s].mid.last() for s in fresh if states[s].mid.last()}
        if not mids:
            return None
        logs = {s: math.log(m) for s, m in mids.items()}
        raw_med = statistics.median(logs.values())
        dt = now - self._last_basis_t if self._last_basis_t else 1.0
        if dt >= 0.5:                 # update basis at most 2x per second
            a = 1 - 0.5 ** (dt / self.hl)
            for s, lm in logs.items():
                st = states[s]
                b = lm - raw_med
                st.basis = b if not st.basis_init else st.basis + a * (b - st.basis)
                st.basis_init = True
            self._last_basis_t = now
        adj = [lm - states[s].basis for s, lm in logs.items()]
        px = math.exp(statistics.median(adj))
        self.series.add(now, px)
        return px
