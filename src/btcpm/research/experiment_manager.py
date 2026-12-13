"""Experiment registry: every tested configuration and its results (JSONL, DuckDB-queryable)."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pandas as pd

KEEP = ("total_trades", "win_rate", "net_profit", "net_roi_pct", "profit_factor", "max_drawdown_pct",
        "sharpe_per_trade", "avg_pnl_per_trade", "fees_paid", "latency_pnl", "momentum_pnl", "missed_opportunities",
        "execution_failure_rate")


def config_hash(params: dict) -> str:
    return hashlib.sha1(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:12]


class ExperimentRegistry:
    def __init__(self, root: Path) -> None:
        self.path = Path(root) / "research" / "experiments.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, strategy: str, params: dict, dataset: str, fidelity: str, split: str, metrics: dict,
               study: str = "", extra: dict | None = None) -> dict:
        row = {"id": f"{int(time.time() * 1000)}-{config_hash(params)}", "ts": time.time(), "study": study,
               "strategy": strategy, "config_hash": config_hash(params), "params": params, "dataset": dataset,
               "fidelity": fidelity, "split": split, **{k: metrics.get(k) for k in KEEP}, **(extra or {})}
        with open(self.path, "a") as f:
            f.write(json.dumps(row, default=str) + "\n")
        return row

    def load(self) -> pd.DataFrame:
        if not self.path.exists():
            return pd.DataFrame()
        rows = [json.loads(x) for x in self.path.read_text().splitlines() if x.strip()]
        return pd.DataFrame(rows)

    def compare(self, study: str | None = None, split: str | None = None) -> pd.DataFrame:
        df = self.load()
        if df.empty:
            return df
        if study:
            df = df[df.study == study]
        if split:
            df = df[df.split == split]
        return df.sort_values("net_profit", ascending=False)
