"""Clocks and timestamp utilities.

* Wall clock (time.time) is used to correlate events across sources.
* Monotonic clock (time.monotonic_ns) is used for local elapsed-time measurement.
* ClockMonitor tracks (recv_ts - exch_ts) per source. That quantity is
  "network delivery delay + clock offset between us and the venue"; it is NOT price
  discovery. Local clock skew is estimated separately from REST server-time probes.
"""
from __future__ import annotations

import statistics
import time
from collections import deque
from datetime import datetime


def wall() -> float:
    return time.time()


def mono_ns() -> int:
    return time.monotonic_ns()


class LiveClock:
    def now(self) -> float:
        return time.time()


class ReplayClock:
    """Clock driven by the event replay (backtests)."""
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def now(self) -> float:
        return self.t


def parse_iso(s: str) -> float:
    """RFC3339 / ISO8601 -> epoch seconds. Handles 'Z' and nanosecond fractions."""
    s = s.strip().replace("Z", "+00:00")
    if "." in s:
        head, rest = s.split(".", 1)
        frac, tz = rest, ""
        for sep in ("+", "-"):
            if sep in rest:
                frac, tz = rest.split(sep, 1)
                tz = sep + tz
                break
        s = f"{head}.{frac[:6].ljust(6, '0')}{tz}"
    dt = datetime.fromisoformat(s)
    return dt.timestamp()


def ms(v) -> float | None:
    return None if v in (None, "", 0, "0") else float(v) / 1000.0


class ClockMonitor:
    def __init__(self, window: int = 2000) -> None:
        self.samples: dict[str, deque] = {}
        self.window = window
        self.skew_probes: dict[str, float] = {}   # source -> local - server (s), rtt-corrected

    def observe(self, source: str, exch_ts: float | None, recv_ts: float) -> None:
        if exch_ts is None:
            return
        self.samples.setdefault(source, deque(maxlen=self.window)).append(recv_ts - exch_ts)

    def record_probe(self, source: str, server_ts: float, t_send: float, t_recv: float) -> None:
        self.skew_probes[source] = (t_send + t_recv) / 2 - server_ts

    def summary(self) -> dict[str, dict]:
        out = {}
        for s, d in self.samples.items():
            if len(d) < 5:
                continue
            xs = sorted(d)
            out[s] = {
                "n": len(xs),
                "median_ms": 1000 * statistics.median(xs),
                "p95_ms": 1000 * xs[int(0.95 * (len(xs) - 1))],
                "min_ms": 1000 * xs[0],
                "local_skew_ms": 1000 * self.skew_probes[s] if s in self.skew_probes else None,
            }
        return out

    def estimated_local_skew(self) -> float | None:
        """Median of REST probes (local - server). None if no probes."""
        v = list(self.skew_probes.values())
        return statistics.median(v) if v else None
