"""Trading performance statistics."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np


def _max_consecutive_losses(pnls: list[float]) -> int:
    best = cur = 0
    for x in pnls:
        cur = cur + 1 if x < 0 else 0
        best = max(best, cur)
    return best


def max_drawdown(curve: list[tuple[float, float]]) -> tuple[float, float]:
    """Returns (max drawdown USD, max drawdown %)."""
    peak, dd_usd, dd_pct = -math.inf, 0.0, 0.0
    for _, e in curve:
        peak = max(peak, e)
        dd_usd = max(dd_usd, peak - e)
        if peak > 0:
            dd_pct = max(dd_pct, 100 * (peak - e) / peak)
    return dd_usd, dd_pct


def drawdown_series(curve: list[tuple[float, float]]) -> list[tuple[float, float]]:
    peak, out = -math.inf, []
    for t, e in curve:
        peak = max(peak, e)
        out.append((t, 100 * (e / peak - 1) if peak > 0 else 0.0))
    return out


def _ratio(x: np.ndarray, downside: bool = False) -> float | None:
    if x.size < 5:
        return None
    sd = np.sqrt(np.mean(np.minimum(x, 0) ** 2)) if downside else x.std(ddof=1)
    return float(x.mean() / sd) if sd > 0 else None


def compute(trades: list[dict], equity_curve: list[tuple[float, float]], initial: float,
            open_positions: int = 0, unrealized: float = 0.0, extra: dict | None = None) -> dict:
    pnls = [t["pnl"] for t in trades]
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x <= 0]
    gp, gl = sum(wins), -sum(losses)
    net = sum(pnls)
    holds = [t["hold_s"] for t in trades]
    end_eq = equity_curve[-1][1] if equity_curve else initial + net + unrealized
    dd_usd, dd_pct = max_drawdown(equity_curve or [(0, initial)])
    rets = np.array([t["return_pct"] / 100 for t in trades])
    daily: dict[str, float] = {}
    for t, e in equity_curve:
        daily[str(int(t // 86400))] = e
    dv = np.array(list(daily.values()))
    dret = np.diff(dv) / dv[:-1] if dv.size > 1 else np.array([])
    sharpe_daily = _ratio(dret) if dret.size >= 5 else None
    notional = [t["shares"] * t["entry_price"] for t in trades]
    out = {
        "starting_balance": initial, "ending_balance": end_eq, "realized_pnl": net, "unrealized_pnl": unrealized,
        "total_equity": end_eq, "net_profit": net, "net_roi_pct": 100 * (end_eq - initial) / initial if initial else 0,
        "total_trades": len(trades), "winning_trades": len(wins), "losing_trades": len(losses),
        "win_rate": len(wins) / len(trades) if trades else None,
        "gross_profit": gp, "gross_loss": gl, "profit_factor": (gp / gl) if gl > 0 else (math.inf if gp > 0 else None),
        "avg_pnl_per_trade": net / len(trades) if trades else None,
        "avg_win": float(np.mean(wins)) if wins else None, "avg_loss": float(np.mean(losses)) if losses else None,
        "avg_risk_reward": (float(np.mean(wins)) / -float(np.mean(losses))) if wins and losses and np.mean(losses) < 0 else None,
        "max_drawdown_usd": dd_usd, "max_drawdown_pct": dd_pct,
        "sharpe_per_trade": _ratio(rets), "sortino_per_trade": _ratio(rets, downside=True),
        "sharpe_daily_annualized": sharpe_daily * math.sqrt(365) if sharpe_daily is not None else None,
        "max_consecutive_losses": _max_consecutive_losses(pnls),
        "avg_holding_s": float(np.mean(holds)) if holds else None,
        "median_holding_s": float(np.median(holds)) if holds else None,
        "fees_paid": sum(t["fees"] for t in trades),
        "latency_pnl": sum(t.get("latency_pnl") or 0 for t in trades),
        "momentum_pnl": sum(t.get("momentum_pnl") or 0 for t in trades),
        "capital_utilization_pct": 100 * float(np.mean(notional)) / initial if notional and initial else 0.0,
        "open_positions": open_positions,
        "by_duration": breakdown(trades, "duration"), "by_vol_regime": breakdown(trades, "vol_regime"),
        "by_hour": breakdown(trades, "hour_utc"), "by_exit_reason": breakdown(trades, "exit_reason"),
        "by_leader": breakdown(trades, "leader"),
    }
    if extra:
        out.update(extra)
    return out


def breakdown(trades: list[dict], key: str) -> dict:
    g: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        g[str(t.get(key))].append(t["pnl"])
    return {k: {"trades": len(v), "pnl": sum(v), "win_rate": sum(1 for x in v if x > 0) / len(v)} for k, v in sorted(g.items())}


def bootstrap_mean_ci(pnls: list[float], n: int = 2000, alpha: float = 0.05, seed: int = 7) -> tuple[float, float] | None:
    if len(pnls) < 10:
        return None
    rng = np.random.default_rng(seed)
    x = np.asarray(pnls)
    means = rng.choice(x, size=(n, x.size), replace=True).mean(axis=1)
    return float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))
