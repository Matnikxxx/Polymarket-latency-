"""Normalized event types shared by live feeds, recorder and backtest replay.

All timestamps are UTC epoch seconds (float). `exch_ts` is the source's own event
timestamp (None when the source does not provide one); `recv_ts` is the local wall-clock
receipt time. They have different semantics and are never mixed.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class Tick:
    """Exchange BTC market data (trade or top-of-book)."""
    source: str
    kind: str                      # "trade" | "bbo"
    recv_ts: float
    exch_ts: float | None = None
    price: float = 0.0             # trade price
    qty: float = 0.0               # trade quantity (BTC)
    side: str | None = None        # trade aggressor: "buy" | "sell"
    bid: float = 0.0
    ask: float = 0.0
    bid_qty: float = 0.0
    ask_qty: float = 0.0
    seq: int | None = None
    trade_id: str | None = None

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2 if self.kind == "bbo" else self.price


@dataclass(slots=True)
class RefTick:
    """Reference price observation (Chainlink stream, on-chain feed, proxies)."""
    source: str                    # "chainlink" | "rtds_binance" | "onchain_feed" | "proxy"
    value: float
    ref_ts: float                  # timestamp attached to the value by the source
    recv_ts: float
    data_type: str = "official"    # official | reconstructed | estimated | missing


@dataclass(slots=True)
class BookEvent:
    """Polymarket CLOB market-channel event for one outcome token."""
    asset_id: str
    kind: str                      # "snapshot" | "delta" | "trade" | "tick_size"
    recv_ts: float
    ts: float | None = None        # server timestamp
    bids: list[tuple[float, float]] = field(default_factory=list)
    asks: list[tuple[float, float]] = field(default_factory=list)
    changes: list[tuple[str, float, float]] = field(default_factory=list)  # (side BUY/SELL, price, size)
    trade_price: float = 0.0
    trade_size: float = 0.0
    trade_side: str | None = None
    tick_size: float | None = None
    hash: str | None = None


@dataclass(slots=True)
class MarketEvent:
    """Market metadata discovered / updated / resolved."""
    market: Any                    # polymarket.market_discovery.Market
    recv_ts: float


def event_time(ev: Any) -> float:
    return ev.recv_ts


def to_record(ev: Any) -> dict:
    d = asdict(ev)
    d["etype"] = type(ev).__name__
    return d
