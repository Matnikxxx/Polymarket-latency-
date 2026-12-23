"""Fill-reality check: were the prices our paper trades used really tradable?

For each closed paper trade, from the recorded Polymarket market channel:
  * entry confirmed  - real trades printed on that token at <= our entry price within N s
  * exit confirmed   - real trades printed at >= our exit price within N s
  * book lag         - local receipt time minus Polymarket's server timestamp (how stale
                       our view was), overall and for the last update before each entry
Then PnL is split by confirmation. Unconfirmed prices may have been stale quotes or taken
by faster traders: a paper fill there is not evidence of a real one.
Clock note: lag mixes network delay with runner-vs-server clock offset (runner uses NTP).
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

WINDOWS = (2.0, 5.0)


def token_map(session_dirs: list[Path]) -> dict[tuple[str, str], str]:
    out = {}
    for d in session_dirs:
        for f in sorted((Path(d) / "markets").glob("*.parquet")):
            for js in pd.read_parquet(f, columns=["market"])["market"]:
                m = json.loads(js)
                if m.get("up_token"):
                    out[(m["slug"], "Up")] = m["up_token"]
                    out[(m["slug"], "Down")] = m["down_token"]
    return out


def _quantiles(x) -> dict:
    x = np.asarray(x, float)
    if not len(x):
        return {"n": 0}
    return {"n": int(len(x)), "median": float(np.median(x)), "p90": float(np.quantile(x, 0.9)),
            "p99": float(np.quantile(x, 0.99))}


def analyze(trades: list[dict], session_dirs: list[Path], lag_sample_every: int = 50) -> dict:
    tmap = token_map(session_dirs)
    tr = [dict(t, token=tmap.get((t["slug"], t["outcome"]))) for t in trades]
    tr = [t for t in tr if t["token"]]
    if not tr:
        return {"trades_matched": 0}
    span = max(WINDOWS)
    wins = defaultdict(list)                       # token -> [(start, end)]
    for t in tr:
        wins[t["token"]] += [(t["entry_ts"] - 30, t["entry_ts"] + span), (t["exit_ts"] - 1, t["exit_ts"] + span)]
    starts = {k: np.array(sorted(s for s, _ in v)) for k, v in wins.items()}
    ends = {k: np.array([e for _, e in sorted(v)]) for k, v in wins.items()}

    keep, lag_sample, n = [], [], 0
    for d in session_dirs:
        for f in sorted((Path(d) / "books").glob("*.parquet")):
            df = pd.read_parquet(f, columns=["asset_id", "kind", "recv_ts", "ts", "trade_price", "trade_size", "trade_side"])
            ok = df.ts.notna()
            lag_sample += list((df.recv_ts[ok] - df.ts[ok]).iloc[::lag_sample_every])
            n += len(df)
            df = df[df.asset_id.isin(wins.keys())]
            mask = np.zeros(len(df), bool)
            for tok, g in df.groupby("asset_id").groups.items():
                r = df.loc[g, "recv_ts"].to_numpy()
                i = np.searchsorted(starts[tok], r, side="right") - 1
                inside = (i >= 0) & (r <= ends[tok][np.clip(i, 0, None)])
                mask[df.index.get_indexer(g)] = inside
            keep.append(df[mask])
    ev = pd.concat(keep, ignore_index=True).sort_values("recv_ts") if keep else pd.DataFrame()
    by_tok = {k: g for k, g in ev.groupby("asset_id")} if len(ev) else {}

    rows = []
    for t in tr:
        g = by_tok.get(t["token"], pd.DataFrame(columns=ev.columns))
        trd = g[g.kind == "trade"]
        prev = g[(g.recv_ts <= t["entry_ts"]) & g.ts.notna()]
        legs = 1 if t["exit_reason"] == "official_resolution" else 2      # settlement has no exit fill
        row = {"slug": t["slug"], "entry_ts": t["entry_ts"], "exit_ts": t["exit_ts"],
               "pnl_1c_worse": t["pnl"] - 0.01 * t["shares"] * legs, "pnl": t["pnl"], "exit_reason": t["exit_reason"], "entry_price": t["entry_price"],
               "exit_price": t["exit_price"], "shares": t["shares"],
               "entry_book_lag_s": float(prev.recv_ts.iloc[-1] - prev.ts.iloc[-1]) if len(prev) else None}
        for w in WINDOWS:
            e = trd[(trd.recv_ts >= t["entry_ts"]) & (trd.recv_ts <= t["entry_ts"] + w)
                    & (trd.trade_price <= t["entry_price"] + 1e-9)]
            x = trd[(trd.recv_ts >= t["exit_ts"]) & (trd.recv_ts <= t["exit_ts"] + w)
                    & (trd.trade_price >= t["exit_price"] - 1e-9)]
            row[f"entry_ok_{w:g}s"] = bool(len(e))
            row[f"entry_vol_{w:g}s"] = float(e.trade_size.sum())
            row[f"exit_ok_{w:g}s"] = bool(len(x))
        rows.append(row)
    r = pd.DataFrame(rows)

    def split(col: str) -> dict:
        out = {}
        for k, g in r.groupby(col):
            out["confirmed" if k else "unconfirmed"] = {"trades": int(len(g)), "pnl": float(g.pnl.sum()),
                                                        "win_rate": float((g.pnl > 0).mean())}
        return out

    both = r["entry_ok_5s"] & r["exit_ok_5s"]
    return {
        "trades_matched": int(len(r)), "trades_total": len(trades), "book_events_scanned": n,
        "book_lag_s_all": _quantiles(lag_sample),
        "book_lag_s_at_entry": _quantiles(r.entry_book_lag_s.dropna()),
        **{f"entry_confirmed_{w:g}s_pct": float(100 * r[f"entry_ok_{w:g}s"].mean()) for w in WINDOWS},
        **{f"exit_confirmed_{w:g}s_pct": float(100 * r[f"exit_ok_{w:g}s"].mean()) for w in WINDOWS},
        "pnl_by_entry_confirmed_5s": split("entry_ok_5s"),
        "pnl_by_exit_confirmed_5s": split("exit_ok_5s"),
        "pnl_both_legs_confirmed_5s": {"trades": int(both.sum()), "pnl": float(r.pnl[both].sum()),
                                       "win_rate": float((r.pnl[both] > 0).mean()) if both.any() else None},
        "pnl_not_both_confirmed_5s": {"trades": int((~both).sum()), "pnl": float(r.pnl[~both].sum())},
        "pnl_1c_worse_per_fill": float(r.pnl_1c_worse.sum()),
        "trades": rows,
        "by_exit_reason": {k: {"trades": int(len(g)), "entry_ok_5s_pct": float(100 * g.entry_ok_5s.mean()),
                               "exit_ok_5s_pct": float(100 * g.exit_ok_5s.mean()), "pnl": float(g.pnl.sum())}
                           for k, g in r.groupby("exit_reason")},
    }
