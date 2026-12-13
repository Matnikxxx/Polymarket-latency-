"""Short-horizon momentum features and a composite continuation score.

All features are computed from information available at time `now` only.
  roc_s, roc_m, roc_l   : log returns (bps) of the composite over short/medium/long windows
  accel                 : roc_s/short - roc_m/medium  (bps/s; positive = speeding up)
  vol_accel             : traded volume rate (short) / volume rate (long)
  trade_imbalance       : (buy - sell) / (buy + sell) over the short window, all venues
  ob_imbalance          : mean top-of-book (bid_qty - ask_qty)/(bid_qty + ask_qty)
  vol_expansion         : realized vol (medium) / realized vol (long)
  persistence           : share of 1 s composite returns in the last `medium` window with
                          the same sign as roc_m (0.5 = random walk)
  agreement             : share of fresh venues whose short return agrees with roc_s
  reversal              : 1 if roc_s opposes roc_m and |roc_s| > 0.5 |roc_m|
score in [-1, 1] (sign = direction). drift_ret_per_s is a raw estimate; strategies shrink it.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from ..feeds.feed_normalizer import ExchangeState, Series


@dataclass
class MomentumFeatures:
    roc_s: float = 0.0
    roc_m: float = 0.0
    roc_l: float = 0.0
    accel: float = 0.0
    vol_accel: float = 1.0
    trade_imbalance: float = 0.0
    ob_imbalance: float = 0.0
    vol_expansion: float = 1.0
    persistence: float = 0.5
    agreement: float = 0.0
    reversal: float = 0.0
    score: float = 0.0
    drift_ret_per_s: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def _ret(series: Series, now: float, lb: float) -> float:
    a, b = series.at(now - lb), series.at(now)
    return 1e4 * math.log(b / a) if a and b else 0.0


def _rv(series: Series, now: float, lb: float, step: float = 1.0) -> float:
    pts = [series.at(now - lb + i * step) for i in range(int(lb / step) + 1)]
    pts = [p for p in pts if p]
    r = [math.log(b / a) for a, b in zip(pts, pts[1:])]
    return math.sqrt(sum(x * x for x in r) / len(r)) if r else 0.0


class MomentumModel:
    def __init__(self, short_s: float = 2.0, medium_s: float = 10.0, long_s: float = 60.0,
                 weights: dict[str, float] | None = None) -> None:
        self.s, self.m, self.l = short_s, medium_s, long_s
        self.w = weights or {"roc": 0.35, "accel": 0.15, "flow": 0.15, "obi": 0.1, "persist": 0.15, "agree": 0.1}

    def features(self, now: float, composite: Series, venues: dict[str, ExchangeState], fresh: list[str]) -> MomentumFeatures:
        f = MomentumFeatures()
        f.roc_s, f.roc_m, f.roc_l = (_ret(composite, now, x) for x in (self.s, self.m, self.l))
        f.accel = f.roc_s / self.s - f.roc_m / self.m
        buy = sell = vol_l = 0.0
        obis, agree = [], 0
        for name in fresh:
            st = venues[name]
            b, s = st.signed_volume(now, self.s)
            buy += b; sell += s
            bl, sl = st.signed_volume(now, self.l)
            vol_l += bl + sl
            if st.bid_qty + st.ask_qty > 0:
                obis.append((st.bid_qty - st.ask_qty) / (st.bid_qty + st.ask_qty))
            r = st.ret_bps(now, self.s)
            if r is not None and f.roc_s != 0 and r * f.roc_s > 0:
                agree += 1
        f.trade_imbalance = (buy - sell) / (buy + sell) if buy + sell > 0 else 0.0
        f.vol_accel = ((buy + sell) / self.s) / (vol_l / self.l) if vol_l > 0 else 1.0
        f.ob_imbalance = sum(obis) / len(obis) if obis else 0.0
        f.agreement = agree / len(fresh) if fresh else 0.0
        rv_m, rv_l = _rv(composite, now, self.m), _rv(composite, now, self.l)
        f.vol_expansion = rv_m / rv_l if rv_l > 0 else 1.0
        pts = [composite.at(now - self.m + i) for i in range(int(self.m) + 1)]
        rets = [b - a for a, b in zip(pts, pts[1:]) if a and b]
        if rets and f.roc_m != 0:
            f.persistence = sum(1 for r in rets if r * f.roc_m > 0) / len(rets)
        f.reversal = 1.0 if f.roc_s * f.roc_m < 0 and abs(f.roc_s) > 0.5 * abs(f.roc_m) else 0.0
        d = 1.0 if f.roc_s >= 0 else -1.0
        w = self.w
        score = (w["roc"] * math.tanh(f.roc_s / 5.0)
                 + w["accel"] * math.tanh(f.accel / 2.0)
                 + w["flow"] * f.trade_imbalance * min(f.vol_accel, 3.0) / 3.0
                 + w["obi"] * f.ob_imbalance
                 + w["persist"] * d * (2 * f.persistence - 1)
                 + w["agree"] * d * f.agreement)
        f.score = max(-1.0, min(1.0, score * (0.5 if f.reversal else 1.0)))
        f.drift_ret_per_s = (f.roc_m / 1e4 / self.m) * max(0.0, 2 * f.persistence - 1) if f.roc_m else 0.0
        return f
