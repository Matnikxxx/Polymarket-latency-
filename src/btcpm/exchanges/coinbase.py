"""Coinbase Advanced Trade BTC-USD connector.

Docs: https://docs.cdp.coinbase.com/advanced-trade/docs/ws-overview
      https://docs.cdp.coinbase.com/advanced-trade/docs/ws-channels
      https://docs.cdp.coinbase.com/exchange/reference/exchangerestapi_getproductcandles
Channels (public market data, no auth): level2 (messages arrive as channel "l2_data"),
market_trades, heartbeats. One channel per subscribe message. `sequence_num` is
per-connection across channels and is used for gap detection.
Aggressor side is inferred from trade price vs the maintained book (quote rule),
falling back to the message's `side` field.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pandas as pd

from ..events import Tick
from ..feeds.timestamp_manager import parse_iso
from ..feeds.websocket_manager import WSFeed
from .base import KLINE_COLUMNS, L2Book, get_json, infer_aggressor


class CoinbaseFeed(WSFeed):
    name = "coinbase"

    def __init__(self, urls, on_event, symbol: str = "BTC-USD", **kw) -> None:
        super().__init__(urls, on_event, **kw)
        self.symbol = symbol
        self.book = L2Book()
        self._last_bbo: tuple = ()

    def subscribe_messages(self):
        return [{"type": "subscribe", "product_ids": [self.symbol], "channel": ch}
                for ch in ("level2", "market_trades", "heartbeats")]

    def parse(self, raw, recv_ts):
        m = json.loads(raw)
        ch = m.get("channel")
        gaps = self.status.seq_gaps
        self.check_seq("conn", m.get("sequence_num"))      # per connection, across ALL channels
        if self.status.seq_gaps > gaps:
            self.request_reconnect()                         # missed messages: resync the L2 book
        if ch not in ("l2_data", "market_trades"):
            return []
        out: list[Tick] = []
        if ch == "l2_data":
            last_et = None
            for ev in m.get("events", []):
                if ev.get("type") == "snapshot":
                    self.book.clear()
                for u in ev.get("updates", []):
                    self.book.set("bid" if u["side"] == "bid" else "ask", float(u["price_level"]), float(u["new_quantity"]))
                    last_et = u.get("event_time") or last_et
            bb, bq, ba, aq = self.book.best()
            if bb and ba and (bb, bq, ba, aq) != self._last_bbo:
                self._last_bbo = (bb, bq, ba, aq)
                ets = parse_iso(last_et) if last_et else (parse_iso(m["timestamp"]) if m.get("timestamp") else None)
                out.append(Tick(self.name, "bbo", recv_ts, ets, bid=bb, ask=ba, bid_qty=bq, ask_qty=aq,
                                seq=m.get("sequence_num")))
            return out
        for ev in m.get("events", []):
            if ev.get("type") == "snapshot":     # historical backfill on subscribe; not live
                continue
            for tr in ev.get("trades", []):
                if self.is_dup(("t", tr["trade_id"])):
                    continue
                px = float(tr["price"])
                fallback = (tr.get("side") or "").lower() or None
                out.append(Tick(self.name, "trade", recv_ts, parse_iso(tr["time"]), price=px,
                                qty=float(tr["size"]), side=infer_aggressor(px, self.book.best()[0], self.book.best()[2], fallback),
                                trade_id=str(tr["trade_id"])))
        return out


async def server_time(client: httpx.AsyncClient, bases: list[str]) -> float:
    return float((await get_json(client, bases, "/time"))["epoch"])


async def klines(client, bases, symbol: str, start: float, end: float, interval_s: int = 60) -> pd.DataFrame:
    rows, t = [], start
    step = 300 * interval_s
    while t < end:
        t1 = min(end, t + step)
        iso = lambda x: datetime.fromtimestamp(x, timezone.utc).isoformat()
        data = await get_json(client, bases, f"/products/{symbol}/candles",
                              {"granularity": interval_s, "start": iso(t), "end": iso(t1)})
        rows += [[k[0], k[3], k[2], k[1], k[4], k[5], "coinbase"] for k in data]
        t = t1
    df = pd.DataFrame(rows, columns=KLINE_COLUMNS)
    return df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
