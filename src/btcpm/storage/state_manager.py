"""Atomic JSON state persistence (paper accounts, positions, orders, trades, checkpoints)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


def atomic_write_json(path: Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=_default))
    os.replace(tmp, path)


def _default(o):
    if hasattr(o, "to_dict"):
        return o.to_dict()
    if hasattr(o, "item"):
        return o.item()
    raise TypeError(f"not JSON serializable: {type(o)}")


def read_json(path: Path, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError:
        bak = p.with_name(p.name + ".corrupt")
        p.replace(bak)
        return default


class StateManager:
    """Persists per-strategy paper state under <data>/state/.

    state/<strategy>.json  : account, positions, open orders, trade history, signal tail
    state/control.json     : stop flag / kill switch
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root) / "state"
        self.root.mkdir(parents=True, exist_ok=True)

    def save_strategy(self, name: str, state: dict) -> None:
        state = dict(state, saved_at=time.time())
        atomic_write_json(self.root / f"{name}.json", state)

    def load_strategy(self, name: str) -> dict | None:
        return read_json(self.root / f"{name}.json")

    def append_jsonl(self, name: str, rows: list[dict]) -> None:
        if not rows:
            return
        with open(self.root / f"{name}.jsonl", "a") as f:
            for r in rows:
                f.write(json.dumps(r, default=_default) + "\n")

    def read_jsonl(self, name: str, tail: int | None = None) -> list[dict]:
        p = self.root / f"{name}.jsonl"
        if not p.exists():
            return []
        lines = p.read_text().splitlines()
        if tail:
            lines = lines[-tail:]
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
        return out

    def control(self) -> dict:
        return read_json(self.root / "control.json", {}) or {}

    def set_control(self, **kw) -> None:
        c = self.control()
        c.update(kw, updated_at=time.time())
        atomic_write_json(self.root / "control.json", c)
