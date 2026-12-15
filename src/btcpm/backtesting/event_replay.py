"""Chronological event replay from recorded sessions or approximate historical data.

Recorded sessions (data/recordings/<session>/...) contain real exchange timestamps,
real local receipt timestamps and real Polymarket order books: fidelity "recorded".

Approximate datasets are built from public history (Binance tick trades, Polymarket
1-minute price history, Gamma metadata and official outcomes). They have NO historical
order book and NO local receipt times: events are stamped with the source timestamp and
the book is a disclosed conservative assumption. Fidelity "approximate".
"""
from __future__ import annotations

import heapq
import json
from pathlib import Path
from typing import Iterator

import pandas as pd

from ..events import BookEvent, MarketEvent, RefTick, Tick
from ..polymarket.market_discovery import Market


def _ticks(df: pd.DataFrame) -> Iterator[tuple[float, int, object]]:
    for r in df.itertuples(index=False):
        seq = None if pd.isna(r.seq) else int(r.seq)
        ex = None if pd.isna(r.exch_ts) else float(r.exch_ts)
        yield r.recv_ts, 1, Tick(r.source, r.kind, float(r.recv_ts), ex, float(r.price), float(r.qty),
                                 None if pd.isna(r.side) else r.side, float(r.bid), float(r.ask), float(r.bid_qty),
                                 float(r.ask_qty), seq, None if pd.isna(r.trade_id) else str(r.trade_id))


def _refs(df: pd.DataFrame):
    for r in df.itertuples(index=False):
        yield r.recv_ts, 2, RefTick(r.source, float(r.value), float(r.ref_ts), float(r.recv_ts), r.data_type)


def _books(df: pd.DataFrame):
    for r in df.itertuples(index=False):
        ts = None if pd.isna(r.ts) else float(r.ts)
        yield r.recv_ts, 3, BookEvent(r.asset_id, r.kind, float(r.recv_ts), ts,
                                      [tuple(x) for x in json.loads(r.bids)], [tuple(x) for x in json.loads(r.asks)],
                                      [tuple(x) for x in json.loads(r.changes)], float(r.trade_price or 0),
                                      float(r.trade_size or 0), None if pd.isna(r.trade_side) else r.trade_side,
                                      None if pd.isna(r.tick_size) else float(r.tick_size))


def _markets(df: pd.DataFrame):
    for r in df.itertuples(index=False):
        yield r.recv_ts, 0, MarketEvent(Market.from_dict(json.loads(r.market)), float(r.recv_ts))


def _stream(d: Path, kind: str, fn, t0: float | None, t1: float | None):
    """One part file at a time (a full session's books do not fit in memory). Parts are
    written in receipt order, so per-part sorting keeps the stream chronological."""
    for f in sorted((d / kind).glob("*.parquet")):
        df = pd.read_parquet(f)
        if t0 is not None:
            df = df[df.recv_ts >= t0]
        if t1 is not None:
            df = df[df.recv_ts < t1]
        if not df.empty:
            yield from fn(df.sort_values("recv_ts", kind="stable"))


def replay_recording(session_dirs: list[Path], t0: float | None = None, t1: float | None = None) -> Iterator[object]:
    """Merge all streams of one or more recorded sessions in receipt-time order.
    Ties are broken deterministically: markets < ticks < refs < books."""
    gens = []
    for d in session_dirs:
        d = Path(d)
        for kind, fn in (("markets", _markets), ("ticks", _ticks), ("refs", _refs), ("books", _books)):
            gens.append(_stream(d, kind, fn, t0, t1))
    for _, _, ev in heapq.merge(*gens, key=lambda x: (x[0], x[1])):
        yield ev


def list_sessions(root: Path) -> list[Path]:
    root = Path(root)
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "ticks").exists()) if root.exists() else []


def approximate_events(trades: pd.DataFrame, pm_prices: pd.DataFrame, markets: list[Market], half_spread: float,
                       depth_shares: float) -> Iterator[object]:
    """Approximate replay.
    trades   : columns exch_ts, price, qty, side, source  (real exchange ticks)
    pm_prices: columns t, token, p                        (real Polymarket price history)
    The book is synthesized as ONE level each side at p -/+ half_spread with `depth_shares`
    (a disclosed assumption, not data). The Binance price is used as the reference proxy
    (data_type="estimated") because historical Chainlink stream values are not public.
    """
    def g_markets():
        for m in markets:
            m2 = Market.from_dict(m.to_dict())
            outcome = m2.outcome
            m2.outcome, m2.closed = None, False
            yield m.start_ts - 60, 0, MarketEvent(m2, m.start_ts - 60)
            if outcome:
                m3 = Market.from_dict(m2.to_dict())
                m3.outcome, m3.closed = outcome, True
                yield m.end_ts + 1, 0, MarketEvent(m3, m.end_ts + 1)

    def g_trades():
        last_ref = 0.0
        for r in trades.itertuples(index=False):
            t = float(r.exch_ts)
            yield t, 1, Tick(r.source, "trade", t, t, float(r.price), float(r.qty), r.side)
            if t - last_ref >= 1.0:
                last_ref = t
                yield t, 2, RefTick("chainlink", float(r.price), t, t, "estimated")

    def g_books():
        for r in pm_prices.itertuples(index=False):
            p = float(r.p)
            bid, ask = max(0.01, round(p - half_spread, 2)), min(0.99, round(p + half_spread, 2))
            yield float(r.t), 3, BookEvent(str(r.token), "snapshot", float(r.t), float(r.t),
                                           [(bid, depth_shares)], [(ask, depth_shares)])

    ms = sorted(g_markets(), key=lambda x: x[0])
    for _, _, ev in heapq.merge(iter(ms), g_trades(), g_books(), key=lambda x: (x[0], x[1])):
        yield ev
