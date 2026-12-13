"""Runs strategies + benchmarks over one event stream with separate virtual accounts."""
from __future__ import annotations

import copy
import time
from typing import Iterable

from ..config import Settings, StrategyCfg
from ..engine import Engine
from ..execution.order_manager import Order
from ..execution.position_manager import Account, Position
from ..risk.risk_manager import RiskManager
from ..strategies import REGISTRY
from .performance_metrics import bootstrap_mean_ci, compute, drawdown_series


class HoldBenchmark:
    """Buy-and-hold benchmark: buys the Up token at the first executable ask of each market
    with fixed notional and holds to official settlement (same broker / fees)."""
    name = "benchmark_buy_up_hold"

    def __init__(self, notional: float = 10.0) -> None:
        self.notional = notional
        self.done: set[str] = set()
        self.signals: list = []
        self.signal_counts: dict = {}
        self.missed = 0

    def bind(self, engine, account, broker, risk) -> None:
        self.engine, self.account, self.broker, self.risk = engine, account, broker, risk

    def evaluate(self, now: float) -> None:
        e = self.engine
        for tok, p in self.account.positions.items():
            b = e.books.get(tok)
            if b and b.best_bid() is not None:
                self.account.marks[tok] = b.best_bid()
        self.account.mark_equity(now)
        for m in e.active_markets():
            if m.slug in self.done:
                continue
            b = e.books.get(m.up_token)
            if not b or b.best_ask() is None:
                continue
            ask = b.best_ask()
            shares = max(round(self.notional / ask, 2), e.s.polymarket.min_order_shares)
            o = Order(self.name, m.slug, m.up_token, "Up", "buy", "market", shares, min(0.99, ask + 0.02), now, now,
                      decision_price=ask, reason="benchmark", meta={"duration": m.duration})
            tmpl = Position(self.name, m.slug, m.up_token, "Up", m.duration, m.end_ts, 0, 0, now, entry_reason="benchmark")
            self.broker.submit(o, now, tmpl)
            self.done.add(m.slug)

    def state(self) -> dict:
        return {"name": self.name, "account": self.account.to_dict()}


def _finalize_unresolved(engine: Engine) -> list[dict]:
    """Positions still open at end of data: settle with official outcome if known, else
    reconstruct from recorded Chainlink (flagged), else mark at executable bid (flagged)."""
    notes = []
    for name, b in engine.brokers.items():
        for tok, p in list(b.account.positions.items()):
            m = engine.markets.get(p.slug)
            if m and m.outcome:
                b.settle(tok, 1.0 if p.outcome == m.outcome else 0.0, engine.now, "official_resolution")
                continue
            if m and engine.now >= m.end_ts and m.price_to_beat is not None and m.resolution_source == "chainlink":
                v = engine.chainlink.value_at(m.end_ts, tolerance=10)
                if v is not None:
                    up = v >= m.price_to_beat
                    win = (p.outcome == "Up") == up
                    b.settle(tok, 1.0 if win else 0.0, engine.now, "reconstructed_resolution")
                    notes.append({"strategy": name, "slug": p.slug, "note": "settled with reconstructed Chainlink outcome"})
                    continue
            book = engine.books.get(tok)
            bid = book.best_bid() if book else None
            b.account.apply_sell(tok, p.shares, bid or 0.0, engine.fee(p.duration, bid or 0.0, p.shares), engine.now,
                                 "end_of_data_mark", {"liquidity": "mark"})
            notes.append({"strategy": name, "slug": p.slug, "note": f"closed at end-of-data bid {bid}"})
    return notes


def run_backtest(settings: Settings, events: Iterable, fidelity: str, strategies: list[str] | None = None,
                 params: dict[str, dict] | None = None, benchmark: bool = True, latency_s: float | None = None,
                 approx_overrides: bool = False) -> dict:
    s = copy.deepcopy(settings)
    params = params or {}
    for n, kv in params.items():
        s.strategies[n] = StrategyCfg(**{**s.strategies[n].model_dump(), **kv})
    if approx_overrides:   # approximate datasets may contain a single venue: disclosed in results
        s.risk = s.risk.model_copy(update={"min_healthy_exchanges": 1})
        for n in list(s.strategies):
            s.strategies[n] = s.strategies[n].model_copy(update={"min_confirmations": 1})
    eng = Engine(s, latency_s=latency_s)
    names = strategies or [n for n, c in s.strategies.items() if c.enabled]
    for n in names:
        eng.add_strategy(n, REGISTRY[n](s.strategies[n]))
    if benchmark:
        bcfg = StrategyCfg(capital_fraction=0.5)
        eng.add_strategy(HoldBenchmark.name, HoldBenchmark(), Account(HoldBenchmark.name, s.risk.initial_capital * 0.5), bcfg)
    t_start = time.time()
    n_ev, t_first = 0, None
    for ev in events:
        if t_first is None:
            t_first = ev.recv_ts
        eng.process(ev)
        n_ev += 1
    notes = _finalize_unresolved(eng)
    results = {}
    for n, st in eng.strategies.items():
        a = st.account
        a.mark_equity(eng.now, force=True)
        m = compute(a.trades, a.equity_curve, a.initial, len(a.positions), a.unrealized(), {
            "signals_by_outcome": dict(st.signal_counts), "missed_opportunities": st.missed,
            "rejected_signals": sum(v for k, v in st.signal_counts.items() if k != "entered"),
            "execution_failures": sum(1 for o in eng.brokers[n].om.history
                                      if o["status"] in ("cancelled", "rejected") and o["filled"] == 0),
            "orders": len(eng.brokers[n].om.history),
            "slippage_cost": a.slippage_cost,
            "pnl_mean_ci95": bootstrap_mean_ci([t["pnl"] for t in a.trades]),
        })
        fails, orders = m["execution_failures"], max(m["orders"], 1)
        m["execution_failure_rate"] = fails / orders
        results[n] = {"metrics": m, "trades": a.trades, "equity_curve": a.equity_curve,
                      "drawdown": drawdown_series(a.equity_curve), "signals": getattr(st, "signals", [])[-500:]}
    results["no_trade_benchmark"] = {"metrics": {"net_profit": 0.0, "net_roi_pct": 0.0, "total_trades": 0}}
    return {"fidelity": fidelity, "approx_overrides": approx_overrides, "events": n_ev, "t_first": t_first, "t_last": eng.now,
            "runtime_s": time.time() - t_start, "strategies": results, "latency": eng.latency.report(),
            "moves": [m.to_dict() for m in eng.latency.done],
            "notes": notes, "params": {n: s.strategies[n].model_dump() for n in names},
            "settings": {"order_latency_s": eng.latency_s, "fees": {k: v.model_dump() for k, v in s.polymarket.fees.items()}}}
