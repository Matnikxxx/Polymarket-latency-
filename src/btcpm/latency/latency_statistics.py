"""Latency distribution statistics."""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Callable, Iterable

import numpy as np

PCTS = (50, 75, 90, 95, 99)


def summarize(values: Iterable[float], unit_scale: float = 1000.0, bins: int = 20) -> dict:
    """Stats in milliseconds (input seconds by default)."""
    x = np.asarray([v for v in values if v is not None and math.isfinite(v)], dtype=float) * unit_scale
    if x.size == 0:
        return {"n": 0}
    pc = np.percentile(x, PCTS)
    hist, edges = np.histogram(x, bins=min(bins, max(1, x.size)))
    return {"n": int(x.size), "mean": float(x.mean()), "median": float(pc[0]), "p75": float(pc[1]),
            "p90": float(pc[2]), "p95": float(pc[3]), "p99": float(pc[4]), "max": float(x.max()),
            "min": float(x.min()), "hist": {"counts": hist.tolist(), "edges": edges.tolist()}}


def by_group(records: list[dict], key: Callable[[dict], str], value: Callable[[dict], float | None]) -> dict:
    g: dict[str, list] = defaultdict(list)
    for r in records:
        v = value(r)
        if v is not None:
            g[key(r)].append(v)
    return {k: {kk: vv for kk, vv in summarize(v).items() if kk != "hist"} for k, v in sorted(g.items())}
