"""Lead-lag (price discovery) estimation between venues.

Each venue's mid is sampled (last value) on a regular grid and differenced into log
returns; the lag k maximizing corr(r_a[t], r_b[t+k]) estimates how many grid steps venue a
leads venue b. Run it twice: on exchange timestamps (closest to genuine price discovery,
but sensitive to venue clock offsets) and on local receipt timestamps (what a trader at
this location actually sees, i.e. discovery + network delivery). A lead that exists on
receipt time but not on exchange time is a network-latency artefact, not discovery.
"""
from __future__ import annotations

import numpy as np


def grid_returns(t: np.ndarray, p: np.ndarray, t0: float, t1: float, step: float) -> np.ndarray:
    grid = np.arange(t0, t1, step)
    idx = np.searchsorted(t, grid, side="right") - 1
    valid = idx >= 0
    px = np.where(valid, p[np.clip(idx, 0, None)], np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.diff(np.log(px))
    return np.nan_to_num(r)


def xcorr_lag(ra: np.ndarray, rb: np.ndarray, max_lag: int) -> tuple[int, float, list[float]]:
    """Positive lag => a leads b by `lag` steps."""
    n = min(len(ra), len(rb))
    ra, rb = ra[:n] - ra[:n].mean(), rb[:n] - rb[:n].mean()
    da, db = np.sqrt((ra * ra).sum()), np.sqrt((rb * rb).sum())
    if da == 0 or db == 0:
        return 0, 0.0, []
    cs = []
    for k in range(-max_lag, max_lag + 1):
        if k >= 0:
            c = (ra[: n - k] * rb[k:]).sum()
        else:
            c = (ra[-k:] * rb[: n + k]).sum()
        cs.append(float(c / (da * db)))
    k = int(np.argmax(cs)) - max_lag
    return k, cs[k + max_lag], cs


def lead_lag_matrix(series: dict[str, tuple[np.ndarray, np.ndarray]], step_s: float = 0.05,
                    max_lag_s: float = 2.0) -> dict:
    names = sorted(series)
    if len(names) < 2:
        return {"pairs": [], "step_s": step_s}
    t0 = max(series[n][0][0] for n in names)
    t1 = min(series[n][0][-1] for n in names)
    if t1 - t0 < 10 * step_s:
        return {"pairs": [], "step_s": step_s}
    rets = {n: grid_returns(*series[n], t0, t1, step_s) for n in names}
    ml = int(max_lag_s / step_s)
    pairs = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            k, c, _ = xcorr_lag(rets[a], rets[b], ml)
            pairs.append({"a": a, "b": b, "lead_ms_a_over_b": k * step_s * 1000, "peak_corr": c})
    score = {n: 0.0 for n in names}
    for p in pairs:
        score[p["a"]] += p["lead_ms_a_over_b"]
        score[p["b"]] -= p["lead_ms_a_over_b"]
    return {"pairs": pairs, "net_lead_ms": score, "step_s": step_s, "span_s": t1 - t0}
