"""Execution-cost analysis for backtests.

Matching itself is done by `execution.paper_broker.PaperBroker`, the same component used
in live paper trading, so live and backtest execution semantics cannot diverge. This
module decomposes the realised costs of a run.
"""
from __future__ import annotations


def cost_breakdown(trades: list[dict], fills: list[dict]) -> dict:
    gross = sum(t["shares"] * (t["exit_price"] - t["entry_price"]) for t in trades)
    fees = sum(t["fees"] for t in trades)
    slip = sum(f.get("slippage", 0.0) for f in fills)
    lat = [f["latency_s"] for f in fills if f.get("latency_s") is not None]
    return {"gross_before_fees": gross, "fees": fees, "slippage_vs_decision": slip, "net": gross - fees,
            "fees_pct_of_gross": 100 * fees / gross if gross > 0 else None,
            "avg_fill_latency_s": sum(lat) / len(lat) if lat else None}
