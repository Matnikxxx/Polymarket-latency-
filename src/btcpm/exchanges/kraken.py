"""Kraken spot BTC/USD connector (WebSocket v2).

Docs: https://docs.kraken.com/api/docs/websocket-v2/trade
      https://docs.kraken.com/api/docs/websocket-v2/ticker  (event_trigger="bbo")
      https://docs.kraken.com/api/docs/rest-api/get-ohlc-data
Trades carry RFC3339 timestamps and consecutive trade_id. Ticker messages carry a
`timestamp` only in newer API versions; when absent exch_ts is None (never invented).
Keepalive: {"method":"ping"}; server also sends heartbeat channel messages.
"""
from __future__ import annotations

import json

import pandas as pd

from ..events import Tick
from ..feeds.timestamp_manager import parse_iso
from ..feeds.websocket_manager import WSFeed
from .base import KLINE_COLUMNS, get_json


class KrakenFeed(WSFeed):
    name = "kraken"

    def __init__(self, urls, on_event, symbol: str = "BTC/USD", **kw) -> None:
        super().__init__(urls, on_event, **kw)
        self.symbol = symbol

    def subscribe_messages(self):
        return [{"method": "subscribe", "params": {"channel": "trade", "symbol": [self.symbol], "snapshot": False}},
                {"method": "subscribe", "params": {"channel": "ticker", "symbol": [self.symbol], "event_trigger": "bbo"}}]

    def app_ping(self):
        return {"method": "ping"}

    def parse(self, raw, recv_ts):
        m = json.loads(raw)
        ch, out = m.get("channel"), []
        if ch == "trade" and m.get("type") == "update":
            for d in m["data"]:
                if self.is_dup(("t", d["trade_id"])) or not self.check_seq("trade", int(d["trade_id"])):
                    continue
                out.append(Tick(self.name, "trade", recv_ts, parse_iso(d["timestamp"]), price=float(d["price"]),
                                qty=float(d["qty"]), side=d["side"], trade_id=str(d["trade_id"]), seq=int(d["trade_id"])))
        elif ch == "ticker":
            for d in m["data"]:
                ts = d.get("timestamp")
                out.append(Tick(self.name, "bbo", recv_ts, parse_iso(ts) if ts else None, bid=float(d["bid"]),
                                bid_qty=float(d["bid_qty"]), ask=float(d["ask"]), ask_qty=float(d["ask_qty"])))
        return out


async def server_time(client, bases) -> float:
    return float((await get_json(client, bases, "/0/public/Time"))["result"]["unixtime"])


async def klines(client, bases, symbol: str, start: float, end: float, interval_s: int = 60) -> pd.DataFrame:
    """Kraken OHLC returns at most the most recent 720 candles regardless of `since`."""
    pair = symbol.replace("/", "").replace("BTC", "XBT")
    res = (await get_json(client, bases, "/0/public/OHLC", {"pair": pair, "interval": interval_s // 60,
                                                             "since": int(start)}))["result"]
    key = next(k for k in res if k != "last")
    rows = [[float(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[6]), "kraken"] for k in res[key]]
    df = pd.DataFrame(rows, columns=KLINE_COLUMNS)
    return df[(df.ts >= start) & (df.ts < end)].reset_index(drop=True)
