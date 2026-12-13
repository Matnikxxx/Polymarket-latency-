"""Reference-price state and time-weighted averages.

Values are treated as a step function: an observation holds from its own `ref_ts`
until the next observation. TWAP over [t0, t1] integrates that step function.
"""
from __future__ import annotations

import bisect
import math

from ..events import RefTick


def step_integral(ts: list[float], vs: list[float], t0: float, t1: float) -> tuple[float, float]:
    """Integral of the step function over [t0, t1] and the covered length (seconds).
    Time before the first observation is not covered (never extrapolated backwards)."""
    if t1 <= t0 or not ts:
        return 0.0, 0.0
    i = max(bisect.bisect_right(ts, t0) - 1, 0)
    total = covered = 0.0
    while i < len(ts) and ts[i] < t1:
        a = max(ts[i], t0)
        b = min(ts[i + 1] if i + 1 < len(ts) else t1, t1)
        if b > a:
            total += vs[i] * (b - a)
            covered += b - a
        i += 1
    return total, covered


def twap(ts: list[float], vs: list[float], t0: float, t1: float) -> float | None:
    total, cov = step_integral(ts, vs, t0, t1)
    return total / cov if cov > 0 else None


class ReferenceState:
    """Chainlink (or other reference) observations ordered by source timestamp."""

    def __init__(self, source: str, max_age: float = 7200) -> None:
        self.source = source
        self.ts: list[float] = []
        self.vs: list[float] = []
        self.recv: list[float] = []
        self.max_age = max_age
        self.basis = 0.0            # EWMA log(ref) - log(composite at ref receipt)
        self.basis_n = 0
        self.anchor_ts: float | None = None   # last basis anchor (see add_anchor)

    def add(self, r: RefTick, composite_at_recv: float | None = None, halflife_updates: float = 20) -> None:
        if self.ts and r.ref_ts <= self.ts[-1]:
            if r.ref_ts == self.ts[-1]:
                return
            i = bisect.bisect_left(self.ts, r.ref_ts)     # late backfill: insert in order
            self.ts.insert(i, r.ref_ts); self.vs.insert(i, r.value); self.recv.insert(i, r.recv_ts)
        else:
            self.ts.append(r.ref_ts); self.vs.append(r.value); self.recv.append(r.recv_ts)
        if composite_at_recv:
            b = math.log(r.value / composite_at_recv)
            a = 1 - 0.5 ** (1 / halflife_updates)
            self.basis = b if self.basis_n == 0 else self.basis + a * (b - self.basis)
            self.basis_n += 1
        if len(self.ts) > 20000:
            cut = bisect.bisect_left(self.ts, self.ts[-1] - self.max_age)
            del self.ts[:cut]; del self.vs[:cut]; del self.recv[:cut]

    def add_anchor(self, ref_value: float, composite_at: float, now: float, weight: float = 0.5) -> None:
        """Basis from a known official reference value at a past time (e.g. a market's
        price-to-beat) vs the composite at that time. Updates the basis only, not the
        observation series. Label: reconstructed."""
        b = math.log(ref_value / composite_at)
        self.basis = b if self.basis_n == 0 else self.basis + weight * (b - self.basis)
        self.basis_n += 1
        self.anchor_ts = now

    def last(self) -> tuple[float, float, float] | None:
        return (self.ts[-1], self.vs[-1], self.recv[-1]) if self.ts else None

    def value_at(self, t: float, tolerance: float = 5.0) -> float | None:
        """Last observation with ref_ts <= t, if it is no older than `tolerance`."""
        i = bisect.bisect_right(self.ts, t) - 1
        if i < 0 or t - self.ts[i] > tolerance:
            return None
        return self.vs[i]

    def first_at_or_after(self, t: float, tolerance: float = 5.0) -> float | None:
        i = bisect.bisect_left(self.ts, t)
        if i >= len(self.ts) or self.ts[i] - t > tolerance:
            return None
        return self.vs[i]

    def update_intervals(self, n: int = 200) -> list[float]:
        return [b - a for a, b in zip(self.ts[-n - 1:-1], self.ts[-n:])]

    def nowcast(self, composite_now: float | None) -> float | None:
        """Estimated current reference = composite * exp(basis). Estimated, not official."""
        if composite_now is None or self.basis_n == 0:
            return None
        return composite_now * math.exp(self.basis)
