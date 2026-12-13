"""Parameter search with train / validation / test splits and walk-forward evaluation.

Selection uses ONLY the training fold; the chosen configuration is then evaluated once on
the following, unseen fold. Folds are contiguous in time (no shuffling -> no leakage).
A configuration must reach `min_trades` in training to be eligible, so a lucky handful of
trades cannot be selected. Every run is written to the experiment registry.
"""
from __future__ import annotations

import itertools
import random
from typing import Callable

from ..config import Settings
from ..backtesting.portfolio_simulator import run_backtest
from .experiment_manager import ExperimentRegistry

DEFAULT_SPACE = {
    "pure_latency": {
        "move_threshold_bps": [4.0, 6.0, 9.0, 12.0],
        "min_confirmations": [1, 2, 3],
        "move_lookback_s": [1.0, 2.0, 4.0],
        "exit_reprice_buffer": [0.0, 0.01, 0.02],
        "max_hold_s": [20, 60, 120],
        "stop_loss": [0.04, 0.06, 0.1],
    },
    "latency_momentum": {
        "move_threshold_bps": [4.0, 6.0, 9.0],
        "min_confirmations": [1, 2, 3],
        "momentum_min_score": [0.1, 0.25, 0.4],
        "drift_shrink": [0.0, 0.3, 0.6],
        "hold_score": [0.1, 0.2, 0.35],
        "trailing_stop": [0.02, 0.04],
        "max_hold_s": [60, 180],
    },
}


def sample_space(space: dict[str, list], n: int | None = None, seed: int = 11) -> list[dict]:
    keys = sorted(space)
    full = [dict(zip(keys, v)) for v in itertools.product(*(space[k] for k in keys))]
    if n is None or n >= len(full):
        return full
    return random.Random(seed).sample(full, n)


def split_by_time(events: list, fractions: list[float]) -> list[list]:
    """Contiguous time folds (events must be sorted by recv_ts)."""
    if not events:
        return [[] for _ in fractions]
    t0, t1 = events[0].recv_ts, events[-1].recv_ts
    cuts = [t0]
    acc = 0.0
    for f in fractions[:-1]:
        acc += f
        cuts.append(t0 + acc * (t1 - t0))
    cuts.append(t1 + 1e-6)
    folds, i = [[] for _ in fractions], 0
    for ev in events:
        while ev.recv_ts >= cuts[i + 1]:
            i += 1
        folds[i].append(ev)
    return folds


def _run(settings, events, fidelity, strategy, params, approx):
    r = run_backtest(settings, events, fidelity, [strategy], {strategy: params}, benchmark=False, approx_overrides=approx)
    return r["strategies"][strategy]["metrics"]


def optimize(settings: Settings, folds: list[list], strategy: str, space: dict | None = None, n_samples: int | None = 40,
             objective: str = "net_profit", min_trades: int = 5, fidelity: str = "recorded", dataset: str = "",
             registry: ExperimentRegistry | None = None, study: str = "", approx: bool = False,
             progress: Callable[[str], None] | None = None) -> dict:
    """Walk-forward: for k = 0..len(folds)-2 select on fold k, test on fold k+1."""
    grid = sample_space(space or DEFAULT_SPACE[strategy], n_samples)
    wf = []
    for k in range(len(folds) - 1):
        train, test = folds[k], folds[k + 1]
        scored = []
        for params in grid:
            m = _run(settings, train, fidelity, strategy, params, approx)
            if registry:
                registry.record(strategy, params, dataset, fidelity, f"train{k}", m, study)
            scored.append((m, params))
        eligible = [(m, p) for m, p in scored if (m.get("total_trades") or 0) >= min_trades]
        if not eligible:
            wf.append({"fold": k, "selected": None, "reason": f"no config with >= {min_trades} training trades",
                       "train_best": None, "test": None})
            continue
        best_m, best_p = max(eligible, key=lambda x: x[0].get(objective) or float("-inf"))
        tm = _run(settings, test, fidelity, strategy, best_p, approx)
        if registry:
            registry.record(strategy, best_p, dataset, fidelity, f"test{k + 1}", tm, study, {"selected_on": f"train{k}"})
        wf.append({"fold": k, "selected": best_p, "train": _brief(best_m), "test": _brief(tm)})
        if progress:
            progress(f"fold {k}: train {best_m.get(objective)} -> test {tm.get(objective)}")
    tests = [w["test"] for w in wf if w.get("test")]
    oos = {
        "folds_evaluated": len(tests),
        "oos_trades": sum(t["total_trades"] for t in tests),
        "oos_net_profit": sum(t["net_profit"] for t in tests),
        "oos_positive_folds": sum(1 for t in tests if t["net_profit"] > 0),
        "is_net_profit": sum(w["train"]["net_profit"] for w in wf if w.get("train")),
    }
    oos["verdict"] = verdict(oos)
    return {"strategy": strategy, "objective": objective, "grid_size": len(grid), "walk_forward": wf, "oos": oos}


def _brief(m: dict) -> dict:
    return {k: m.get(k) for k in ("total_trades", "net_profit", "win_rate", "profit_factor", "max_drawdown_pct",
                                  "fees_paid", "avg_pnl_per_trade")}


def verdict(oos: dict) -> str:
    if oos["folds_evaluated"] == 0 or oos["oos_trades"] < 20:
        return "INSUFFICIENT_DATA: not enough out-of-sample trades to judge profitability"
    if oos["oos_net_profit"] <= 0:
        return "NOT_PROFITABLE out-of-sample after costs"
    if oos["oos_positive_folds"] < max(2, (oos["folds_evaluated"] + 1) // 2):
        return "INCONCLUSIVE: positive total but not consistent across folds"
    return "PROFITABLE out-of-sample on this dataset (verify on more data before trusting)"
