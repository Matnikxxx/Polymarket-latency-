"""Builds the JSON snapshots consumed by the static dashboard (GitHub Pages / artifact)
and the Streamlit app. Snapshots are published data, not a live backend."""
from __future__ import annotations

import csv
import json
import os
import time
from pathlib import Path

from ..backtesting.performance_metrics import compute, drawdown_series
from ..storage.state_manager import StateManager, atomic_write_json, read_json


def _series(s, now: float, span: float = 900, step: float = 1.0) -> list:
    out, t = [], now - span
    while t <= now:
        v = s.at(t)
        if v:
            out.append([round(t, 1), round(v, 2)])
        t += step
    return out


def strategy_view(st_state: dict, marks_live: dict | None = None) -> dict:
    a = st_state["account"]
    trades = a.get("trades", [])
    marks = {**a.get("marks", {}), **(marks_live or {})}
    positions = []
    unreal = 0.0
    for tok, p in a.get("positions", {}).items():
        mk = marks.get(tok)
        u = (mk - p["avg_price"]) * p["shares"] if mk is not None else None
        unreal += u or 0.0
        positions.append({**{k: p[k] for k in ("slug", "outcome", "duration", "shares", "avg_price", "opened_ts",
                                                "entry_reason", "entry_fair", "entry_edge", "status", "market_end")},
                          "mark": mk, "unrealized": u})
    curve = [tuple(x) for x in a.get("equity_curve", [])]
    m = compute(trades, curve, a["initial"], len(positions), unreal, {
        "signals_by_outcome": st_state.get("signal_counts", {}), "missed_opportunities": st_state.get("missed", 0),
        "rejections": st_state.get("rejections", {})})
    return {"metrics": m, "positions": positions, "open_orders": st_state.get("open_orders", []),
            "order_history": st_state.get("order_history", [])[-200:], "trades": trades[-500:],
            "equity_curve": curve[-3000:], "drawdown": drawdown_series(curve)[-3000:],
            "kill": st_state.get("kill", {}), "cash": a.get("cash"), "initial": a["initial"]}


def live_snapshot(session, final: bool = False) -> dict:
    e = session.engine
    now = time.time()
    venues = {}
    for n, v in e.venues.items():
        b, s = v.signed_volume(now, 60)
        venues[n] = {"bid": v.bid, "ask": v.ask, "mid": v.mid.last(), "spread_bps": v.spread_bps, "last_price": v.last_price,
                     "change_1m_bps": v.ret_bps(now, 60), "change_10s_bps": v.ret_bps(now, 10), "volume_1m": b + s,
                     "buy_volume_1m": b, "sell_volume_1m": s, "trades_1m": len(v.trades.window(now - 60, now)[0]),
                     "last_update": v.last_update, "last_exch_ts": v.last_exch_ts, "basis_bps": 1e4 * v.basis,
                     "quote": session.s.exchanges[n].quote if n in session.s.exchanges else None}
    cl = e.chainlink.last()
    rb = e.rtds_binance.last()
    strategies = {}
    for name, st in e.strategies.items():
        strategies[name] = strategy_view(st.state(), dict(st.account.marks))
        strategies[name]["signals"] = st.signals[-300:]
        strategies[name]["last_move"] = st.last_move
    hist = {n: _series(v.mid, now) for n, v in e.venues.items()}
    hist["composite"] = _series(e.composite.series, now)
    hist["chainlink"] = [[round(t, 1), v] for t, v in zip(e.chainlink.ts[-900:], e.chainlink.vs[-900:])]
    return {
        "generated_at": now, "paper_only": True, "final": final,
        "session": {"started": session.started, "duration_s": session.duration_s, "running": not final,
                    "stop_reason": session.stop_reason, "uptime_s": now - session.started},
        "feeds": {f.name: f.status.as_dict(now, f.stale_after_s) for f in session.all_feeds()},
        "connectivity": session.connectivity,
        "event_counts": e.event_counts,
        "venues": venues, "composite": e.composite_px,
        "volatility": {"sigma_bps_per_sqrt_s": 1e4 * e.vol.sigma, "regime": e.vol.regime()},
        "chainlink": {"value": cl[1] if cl else None, "ref_ts": cl[0] if cl else None, "recv_ts": cl[2] if cl else None,
                      "age_s": (now - cl[2]) if cl else None, "data_type": "official" if cl else "missing",
                      "nowcast": e.chainlink.nowcast(e.composite_px), "nowcast_type": "estimated" if cl else "reconstructed",
                      "basis_bps": 1e4 * e.chainlink.basis, "basis_anchors": e.chainlink.basis_n,
                      "basis_source": "chainlink_stream" if cl else ("price_to_beat_anchors" if e.chainlink.basis_n else "none"),
                      "last_anchor_ts": e.chainlink.anchor_ts, "ptb_fills": e.ptb_fills,
                      "update_interval": _stats(e.chainlink.update_intervals())},
        "rtds_binance": {"value": rb[1] if rb else None, "ref_ts": rb[0] if rb else None},
        "polybolt": getattr(getattr(session, "polybolt", None), "state", None),   # acks/sources only, no credentials
        "price_history": hist,
        "markets": e.market_view(),
        "latency": e.latency.report(),
        "strategies": strategies,
        "fee_rates_bps": session.fee_rates,
    }


def _stats(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    s = sorted(xs)
    return {"n": len(s), "median_s": s[len(s) // 2], "p95_s": s[int(0.95 * (len(s) - 1))], "max_s": s[-1]}


def build_site_data(data_dir: Path, out_dir: Path, settings=None) -> dict:
    """Merge persisted state + last live snapshot + research outputs into site/data/."""
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sm = StateManager(data_dir)
    snap = read_json(data_dir / "state" / "live_snapshot.json", {}) or {}
    snap.setdefault("paper_only", True)
    snap["published_at"] = time.time()
    if snap.get("session", {}).get("running") and time.time() - snap.get("generated_at", 0) > 300:
        snap["session"]["running"] = False
        snap["session"]["stale_note"] = "snapshot older than 5 min: session no longer running"
    strategies = snap.get("strategies", {})
    for f in sorted((data_dir / "state").glob("*.json")):
        if f.stem in ("control", "live_snapshot"):
            continue
        st = read_json(f)
        if not st or "account" not in st:
            continue
        v = strategy_view(st)
        v["signals"] = sm.read_jsonl(f"signals_{f.stem}", tail=300) or strategies.get(f.stem, {}).get("signals", [])
        strategies[f.stem] = v
    snap["strategies"] = strategies
    snap["sessions"] = sm.read_jsonl("sessions", tail=50)
    snap["repo"] = os.environ.get("GITHUB_REPOSITORY", "")
    if settings is not None:
        snap["config"] = {"risk": settings.risk.model_dump(),
                          "strategies": {k: v.model_dump() for k, v in settings.strategies.items()},
                          "paper": settings.paper.model_dump(),
                          "fees": {k: v.model_dump() for k, v in settings.polymarket.fees.items()}}
    rdir = data_dir / "research"
    snap["research"] = {
        "backtest": read_json(rdir / "latest_backtest.json"),
        "optimization": read_json(rdir / "latest_optimization.json"),
        "report": read_json(rdir / "research_report.json"),
        "coverage": read_json(data_dir / "historical" / "coverage_report.json"),
    }
    exps = []
    p = rdir / "experiments.jsonl"
    if p.exists():
        exps = [json.loads(x) for x in p.read_text().splitlines()[-500:] if x.strip()]
    snap["research"]["experiments"] = exps
    atomic_write_json(out_dir / "snapshot.json", snap)
    (out_dir / "snapshot.js").write_text("window.SNAPSHOT = " + json.dumps(snap, default=str) + ";\n")
    _csv(out_dir / "trades.csv", [t for s in strategies.values() for t in s.get("trades", [])])
    _csv(out_dir / "signals.csv", [x for s in strategies.values() for x in s.get("signals", [])])
    _csv(out_dir / "experiments.csv", [{k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in e.items()} for e in exps])
    return snap


def _csv(path: Path, rows: list[dict]) -> None:
    keys: list[str] = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys or ["empty"])
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in r.items()})
