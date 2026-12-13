"""Parquet storage: buffered event recorder and partitioned dataset writer."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Iterable

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from ..events import BookEvent, MarketEvent, RefTick, Tick

COMPRESSION = "zstd"


def write_parquet(df: pd.DataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    pq.write_table(pa.Table.from_pandas(df, preserve_index=False), tmp, compression=COMPRESSION)
    tmp.replace(path)
    return path


def read_parquet_dir(path: Path, pattern: str = "*.parquet") -> pd.DataFrame:
    files = sorted(Path(path).rglob(pattern))
    if not files:
        return pd.DataFrame()
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


class EventRecorder:
    """Records normalized live events to Parquet part files (one directory per session).

    Layout: <root>/<session_id>/{ticks,refs,books,markets}/part-<n>.parquet
    These recordings are the high-fidelity input of the event-driven backtester
    (they contain real exchange timestamps AND real local receipt timestamps).
    """

    def __init__(self, root: Path, session_id: str | None = None, flush_every: int = 20000) -> None:
        self.session_id = session_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:6]
        self.dir = Path(root) / self.session_id
        self.flush_every = flush_every
        self.buf: dict[str, list] = {"ticks": [], "refs": [], "books": [], "markets": []}
        self.parts = 0
        self.counts = {k: 0 for k in self.buf}

    def add(self, ev) -> None:
        if isinstance(ev, Tick):
            self.buf["ticks"].append((ev.source, ev.kind, ev.recv_ts, ev.exch_ts, ev.price, ev.qty, ev.side,
                                      ev.bid, ev.ask, ev.bid_qty, ev.ask_qty, ev.seq, ev.trade_id))
        elif isinstance(ev, RefTick):
            self.buf["refs"].append((ev.source, ev.value, ev.ref_ts, ev.recv_ts, ev.data_type))
        elif isinstance(ev, BookEvent):
            self.buf["books"].append((ev.asset_id, ev.kind, ev.recv_ts, ev.ts, json.dumps(ev.bids), json.dumps(ev.asks),
                                      json.dumps(ev.changes), ev.trade_price, ev.trade_size, ev.trade_side, ev.tick_size))
        elif isinstance(ev, MarketEvent):
            self.buf["markets"].append((ev.recv_ts, json.dumps(ev.market.to_dict())))
        if sum(len(v) for v in self.buf.values()) >= self.flush_every:
            self.flush()

    COLS = {
        "ticks": ["source", "kind", "recv_ts", "exch_ts", "price", "qty", "side", "bid", "ask", "bid_qty", "ask_qty", "seq", "trade_id"],
        "refs": ["source", "value", "ref_ts", "recv_ts", "data_type"],
        "books": ["asset_id", "kind", "recv_ts", "ts", "bids", "asks", "changes", "trade_price", "trade_size", "trade_side", "tick_size"],
        "markets": ["recv_ts", "market"],
    }

    def flush(self) -> None:
        for k, rows in self.buf.items():
            if not rows:
                continue
            df = pd.DataFrame(rows, columns=self.COLS[k])
            if k == "ticks":
                df["seq"] = df["seq"].astype("float64")
                df["trade_id"] = df["trade_id"].astype("string")
            write_parquet(df, self.dir / k / f"part-{self.parts:05d}.parquet")
            self.counts[k] += len(rows)
            rows.clear()
        self.parts += 1

    def close(self) -> dict:
        self.flush()
        meta = {"session_id": self.session_id, "counts": self.counts, "closed_at": time.time(), "fidelity": "recorded"}
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "meta.json").write_text(json.dumps(meta, indent=1))
        return meta


def iter_rows(df: pd.DataFrame) -> Iterable[tuple]:
    return df.itertuples(index=False, name=None)
