"""Buy-and-hold study: does the model beat Polymarket's price when a share is held to settlement?

At fixed times before expiry, `observe` stores the model probability, the executable asks after
the order delay, and the official outcome. `summarize` then tests one rule, fixed before any result was seen:
buy the first outcome per market with fair - ask - entry fee >= min_edge, hold to settlement.
"""
from __future__ import annotations

import heapq
from collections import defaultdict
from typing import Iterable

import numpy as np

from ..config import Settings
from ..engine import Engine
from ..events import BookEvent, MarketEvent

TAUS = {"5m": (240, 180, 120, 60, 30), "15m": (780, 600, 300, 120, 60)}
SHARES = 25.0
CONFIRM_S = 5.0


def observe(settings: Settings, events: Iterable[object], shares: float = SHARES) -> list[dict]:
    eng = Engine(settings)
    lat = eng.latency_s
    todo: list[tuple[float, int, str, dict]] = []      # (due, order, step, row)
    rows, seen, outcomes, n = [], set(), {}, 0
    watch: dict[str, list[tuple[dict, str]]] = defaultdict(list)
    for ev in events:
        # act on what was known before this event arrived
        while todo and todo[0][0] <= ev.recv_ts:
            due, _, step, r = heapq.heappop(todo)
            m = eng.markets.get(r["slug"])
            if m is None or due < eng.now - 1.0 or ev.recv_ts - eng.now > 1.0:      # late, or a gap in the recording
                continue
            books = {"up": eng.books.get(m.up_token), "down": eng.books.get(m.down_token)}
            if step == "decide":
                pred = eng.predict(m)
                if pred is None or any(b is None or not b.initialized or b.mid() is None for b in books.values()):
                    continue
                r.update(p_up=pred.p_up, up_mid=books["up"].mid(), threshold=pred.threshold_type, sigma=eng.vol.sigma,
                         lag=max(b.server_lag or 0.0 for b in books.values()))
                for k, b in books.items():
                    r[f"{k}_ask"] = b.best_ask()
                    r[f"{k}_ask_fee"] = eng.fee(m.duration, r[f"{k}_ask"])
                n += 1
                heapq.heappush(todo, (due + lat, n, "fill", r))
            elif step == "fill":
                for k, b in books.items():
                    q, px = b.sweep("buy", shares, limit=r[f"{k}_ask"])       # never pay more than decided
                    r[f"{k}_fill"], r[f"{k}_px"], r[f"{k}_low_trade"] = q, px, None
                    r[f"{k}_fee"] = eng.fee(m.duration, px) if q else 0.0
                    watch[b.asset_id].append((r, k))
                r["fill_ts"] = due
                rows.append(r)
        eng.process(ev)
        if isinstance(ev, BookEvent) and ev.kind == "trade" and ev.asset_id in watch:
            live = [(r, k) for r, k in watch[ev.asset_id] if ev.recv_ts <= r["fill_ts"] + CONFIRM_S]
            for r, k in live:
                low = r[f"{k}_low_trade"]
                r[f"{k}_low_trade"] = ev.trade_price if low is None else min(low, ev.trade_price)
            watch[ev.asset_id] = live
        elif isinstance(ev, MarketEvent):
            m = ev.market
            if m.outcome:
                outcomes[m.slug] = m.outcome
            if m.slug not in seen and m.duration in TAUS and m.up_token:
                seen.add(m.slug)
                for tau in TAUS[m.duration]:
                    if m.end_ts - tau >= ev.recv_ts:
                        n += 1
                        heapq.heappush(todo, (m.end_ts - tau, n, "decide",
                                              {"slug": m.slug, "duration": m.duration, "end_ts": m.end_ts, "tau": tau}))
    for r in rows:
        r["outcome"] = outcomes.get(r["slug"])
    return rows


def pick_bets(rows: list[dict], min_edge: float = 0.03, max_lag_s: float = 1.0, min_shares: float = 5.0) -> list[dict]:
    """One bet per market: the first checkpoint with enough edge after the entry fee."""
    bets, done = [], set()
    for r in sorted(rows, key=lambda r: r["fill_ts"]):
        if r["outcome"] is None or r["slug"] in done or r["lag"] > max_lag_s:
            continue
        for k, fair in (("up", r["p_up"]), ("down", 1 - r["p_up"])):
            # decided on the ask seen at decision time; the fill comes from the later book
            ask = r[f"{k}_ask"]
            if not 0.05 <= ask <= 0.95 or fair - ask - r[f"{k}_ask_fee"] < min_edge:
                continue
            done.add(r["slug"])                          # an unfilled order still uses up the market
            q, px = r[f"{k}_fill"], r[f"{k}_px"]
            if q >= min_shares:
                win = r["outcome"].lower() == k
                low = r[f"{k}_low_trade"]
                bets.append({"slug": r["slug"], "duration": r["duration"], "tau": r["tau"], "ts": r["fill_ts"], "side": k,
                             "fair": fair, "price": px, "shares": q, "win": win,
                             "pnl": q * (float(win) - px - r[f"{k}_fee"]), "confirmed": low is not None and low <= px + 1e-9})
            break
    return bets


def summarize(rows: list[dict], min_edge: float = 0.03, seed: int = 1) -> dict:
    ok = [r for r in rows if r["outcome"] is not None]
    if not ok:
        return {"observations": 0}
    y = np.array([r["outcome"] == "Up" for r in ok], float)
    p, q = np.array([r["p_up"] for r in ok]), np.array([r["up_mid"] for r in ok])
    bets = pick_bets(ok, min_edge)
    pnl = np.array([b["pnl"] for b in bets])
    conf = [b["pnl"] for b in bets if b["confirmed"]]
    hours = defaultdict(float)                           # 5m and 15m bets in the same hour share one BTC path
    for b in bets:
        hours[int(b["ts"] // 3600)] += b["pnl"]
    h = np.array(list(hours.values()))
    ci = None
    if len(h) > 1:
        rng = np.random.default_rng(seed)
        ci = [float(x) for x in np.quantile(rng.choice(h, (10000, len(h))).sum(1), (0.025, 0.975))]
    cal = []
    for lo in np.arange(0, 1, 0.1):
        s = (p >= lo) & (p < lo + 0.1 if lo < 0.89 else p <= 1)
        if s.any():
            cal.append({"model": float(p[s].mean()), "market": float(q[s].mean()), "actual": float(y[s].mean()), "n": int(s.sum())})
    return {"observations": len(ok), "markets": len({r["slug"] for r in ok}),
            "brier_model": float(np.mean((p - y) ** 2)), "brier_market": float(np.mean((q - y) ** 2)),
            "calibration_up": cal, "bets": len(bets), "win_rate": float(np.mean([b["win"] for b in bets])) if bets else None,
            "avg_price": float(np.mean([b["price"] for b in bets])) if bets else None,
            "avg_model_prob": float(np.mean([b["fair"] for b in bets])) if bets else None,
            "best": float(pnl.sum()), "best_ci95": ci, "realistic": float(sum(conf)), "realistic_bets": len(conf),
            "worst": float(pnl.sum() - 0.01 * sum(b["shares"] for b in bets))}
