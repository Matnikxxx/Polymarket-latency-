"""Answers the project's research questions from recorded sessions and backtest results.

Every answer carries its sample size; with too little data the answer says so instead of
guessing.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from ..latency.latency_statistics import summarize
from ..latency.price_discovery import lead_lag_matrix

MIN_N = 20


def _enough(n: int) -> str | None:
    return None if n >= MIN_N else f"insufficient sample (n={n} < {MIN_N})"


def venue_mid_series(ticks: pd.DataFrame, time_col: str) -> dict:
    out = {}
    for src, g in ticks.groupby("source"):
        bbo = g[g.kind == "bbo"].dropna(subset=[time_col])
        if len(bbo) < 50:
            bbo = g[g.kind == "trade"].dropna(subset=[time_col]).assign(bid=lambda x: x.price, ask=lambda x: x.price)
        if len(bbo) < 50:
            continue
        bbo = bbo.sort_values(time_col)
        out[src] = (bbo[time_col].to_numpy(dtype=float), ((bbo.bid + bbo.ask) / 2).to_numpy(dtype=float))
    return out


def price_discovery(ticks: pd.DataFrame, step_s: float = 0.05, max_lag_s: float = 2.0) -> dict:
    """Q1/Q3: lead-lag on exchange timestamps (discovery) vs receipt timestamps (delivery)."""
    return {"exchange_time": lead_lag_matrix(venue_mid_series(ticks, "exch_ts"), step_s, max_lag_s),
            "receipt_time": lead_lag_matrix(venue_mid_series(ticks, "recv_ts"), step_s, max_lag_s),
            "note": "Leads present on receipt time but not on exchange time reflect network delivery, not price discovery."}


def chainlink_lag(ticks: pd.DataFrame, refs: pd.DataFrame, max_lag_s: float = 10.0) -> dict:
    """Lag (ref_ts) at which the Chainlink stream best tracks the composite exchange price."""
    cl = refs[refs.source == "chainlink"].sort_values("ref_ts")
    if len(cl) < 30:
        return {"n": len(cl), "note": _enough(len(cl))}
    series = venue_mid_series(ticks, "exch_ts")
    if not series:
        return {"n": 0}
    allt = np.concatenate([v[0] for v in series.values()])
    allp = np.concatenate([v[1] for v in series.values()])
    o = np.argsort(allt)
    comp = {"composite": (allt[o], allp[o]), "chainlink": (cl.ref_ts.to_numpy(float), cl.value.to_numpy(float))}
    res = lead_lag_matrix(comp, step_s=0.5, max_lag_s=max_lag_s)
    iv = np.diff(cl.ref_ts.to_numpy(float))
    return {"lead_lag": res, "update_interval": summarize(iv), "n": len(cl),
            "receipt_minus_ref": summarize((cl.recv_ts - cl.ref_ts).to_numpy(float))}


def from_moves(moves: list[dict], order_latency_s: float) -> dict:
    """Q2, Q4-Q9, Q12, Q13 from latency-monitor move records."""
    pm = [(mv, slug, d) for mv in moves for slug, d in mv.get("polymarket", {}).items()]
    out: dict = {"moves": len(moves), "market_observations": len(pm)}
    # Q2: movement size vs opportunity
    buckets = defaultdict(list)
    for mv, _, d in pm:
        b = min(int(abs(mv["leader_ret_bps"]) // 3) * 3, 30)
        buckets[f"{b}-{b + 3}bps"].append(d.get("edge0"))
    out["q2_move_size_vs_edge"] = {k: {"n": len(v), "share_with_edge": float(np.mean([x is not None and x > 0 for x in v])),
                                       "median_edge": float(np.nanmedian([x for x in v if x is not None])) if any(x is not None for x in v) else None}
                                   for k, v in sorted(buckets.items())}
    # Q4: Polymarket repricing time
    out["q4_polymarket_first_reaction_ms"] = summarize([d.get("first_reaction_lag") for _, _, d in pm])
    out["q4_polymarket_reprice80_ms"] = summarize([d.get("reprice80_lag") for _, _, d in pm])
    # Q5: Chainlink before/after Polymarket
    both = [(mv["chainlink"].get("same_dir_recv_lag"), d.get("first_reaction_lag")) for mv, _, d in pm
            if mv["chainlink"].get("same_dir_recv_lag") is not None and d.get("first_reaction_lag") is not None]
    out["q5_chainlink_before_polymarket_share"] = (float(np.mean([c < p for c, p in both])) if both else None, len(both))
    # Q6/Q7: by market duration and remaining expiry
    by_dur, by_tau = defaultdict(list), defaultdict(list)
    for _, _, d in pm:
        by_dur[d["duration"]].append(d.get("edge0"))
        if d.get("tau") is not None:
            tb = "<60s" if d["tau"] < 60 else "60-180s" if d["tau"] < 180 else "180-600s" if d["tau"] < 600 else ">600s"
            by_tau[tb].append(d.get("edge0"))
    f = lambda v: {"n": len(v), "share_with_edge": float(np.mean([x is not None and x > 0 for x in v])) if v else None}
    out["q6_by_duration"] = {k: f(v) for k, v in by_dur.items()}
    out["q7_by_time_to_expiry"] = {k: f(v) for k, v in by_tau.items()}
    # Q8/Q9: do volume / order-book imbalance predict continuation?
    rows = [(mv["features"].get("vol_accel"), mv["features"].get("ob_imbalance") * mv["direction"],
             mv["features"].get("trade_imbalance") * mv["direction"], mv["post_ret_bps"])
            for mv in moves if mv.get("features") and mv.get("post_ret_bps") is not None]
    out["q8_q9_feature_predictiveness"] = _feature_tests(rows)
    # Q12: false signals (move reverses within horizon)
    post = [mv["post_ret_bps"] for mv in moves if mv.get("post_ret_bps") is not None]
    out["q12_false_signal_rate"] = {"n": len(post), "rate": float(np.mean([x < 0 for x in post])) if post else None,
                                    "note": _enough(len(post))}
    # Q13: Polymarket repriced before a simulated order could arrive
    fr = [d.get("first_reaction_lag") for _, _, d in pm if d.get("first_reaction_lag") is not None]
    out["q13_repriced_before_execution"] = {"n": len(fr), "share": float(np.mean([x < order_latency_s for x in fr])) if fr else None,
                                            "order_latency_s": order_latency_s}
    out["opportunity_window_ms"] = summarize([d.get("opportunity_window") for _, _, d in pm])
    return out


def _feature_tests(rows: list[tuple]) -> dict:
    if len(rows) < MIN_N:
        return {"n": len(rows), "note": _enough(len(rows))}
    a = np.array(rows, dtype=float)
    res = {"n": len(rows)}
    for i, name in enumerate(("volume_acceleration", "signed_ob_imbalance", "signed_trade_imbalance")):
        x, y = a[:, i], a[:, 3]
        ok = np.isfinite(x) & np.isfinite(y)
        if ok.sum() < MIN_N:
            continue
        rho, p = stats.spearmanr(x[ok], y[ok])
        hi = y[ok][x[ok] > np.median(x[ok])]
        lo = y[ok][x[ok] <= np.median(x[ok])]
        res[name] = {"spearman_rho": float(rho), "p_value": float(p),
                     "continuation_rate_high": float(np.mean(hi > 0)) if hi.size else None,
                     "continuation_rate_low": float(np.mean(lo > 0)) if lo.size else None}
    return res


def from_backtest(result: dict) -> dict:
    """Q10, Q11, Q14 from a backtest result containing both strategies."""
    st = result.get("strategies", {})
    out = {}
    pl, lm = st.get("pure_latency", {}).get("metrics"), st.get("latency_momentum", {}).get("metrics")
    if pl and lm:
        out["q10_momentum_vs_pure"] = {"pure_latency_net": pl["net_profit"], "latency_momentum_net": lm["net_profit"],
                                       "pure_trades": pl["total_trades"], "momentum_trades": lm["total_trades"],
                                       "momentum_pnl_component": lm.get("momentum_pnl")}
    out["q11_exit_methods"] = {n: x["metrics"].get("by_exit_reason") for n, x in st.items() if "metrics" in x and "by_exit_reason" in x["metrics"]}
    costs = {}
    for n, x in st.items():
        tr = x.get("trades") or []
        if tr:
            gross = sum(t["shares"] * (t["exit_price"] - t["entry_price"]) for t in tr)
            fees = sum(t["fees"] for t in tr)
            costs[n] = {"gross_before_fees": gross, "fees": fees, "net": gross - fees,
                        "slippage_vs_decision": x["metrics"].get("slippage_cost"),
                        "share_of_gross_lost_to_fees": fees / gross if gross > 0 else None}
    out["q14_costs"] = costs
    return out


def load_recordings(dirs: list[Path]) -> tuple[pd.DataFrame, pd.DataFrame]:
    t, r = [], []
    for d in dirs:
        for f in sorted((Path(d) / "ticks").glob("*.parquet")):
            t.append(pd.read_parquet(f))
        for f in sorted((Path(d) / "refs").glob("*.parquet")):
            r.append(pd.read_parquet(f))
    return (pd.concat(t, ignore_index=True) if t else pd.DataFrame(),
            pd.concat(r, ignore_index=True) if r else pd.DataFrame())
