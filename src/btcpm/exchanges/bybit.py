"""Bybit spot BTCUSDT connector.

Docs: https://bybit-exchange.github.io/docs/v5/websocket/public/trade
      https://bybit-exchange.github.io/docs/v5/websocket/public/orderbook
      https://bybit-exchange.github.io/docs/v5/market/kline
Keepalive: {"op":"ping"} every 20 s. orderbook.1 pushes snapshots; `u` is the update id
(u == 1 means service restart -> reset).
"""
from __future__ import annotations

import json

import pandas as pd

from ..events import Tick
from ..feeds.websocket_manager import WSFeed
from .base import KLINE_COLUMNS, get_json

INTERVALS = {60: "1", 300: "5", 900: "15", 3600: "60"}


class BybitFeed(WSFeed):
    name = "bybit"

    def __init__(self, urls, on_event, symbol: str = "BTCUSDT", **kw) -> None:
        super().__init__(urls, on_event, **kw)
        self.symbol = symbol
        self._bid = self._ask = (0.0, 0.0)

    def subscribe_messages(self):
        return [{"op": "subscribe", "args": [f"publicTrade.{self.symbol}", f"orderbook.1.{self.symbol}"]}]

    def app_ping(self):
        return {"op": "ping"}

    def parse(self, raw, recv_ts):
        m = json.loads(raw)
        topic = m.get("topic", "")
        if topic.startswith("publicTrade."):
            out = []
            for d in m["data"]:
                if self.is_dup(("t", d["i"])):
                    continue
                out.append(Tick(self.name, "trade", recv_ts, d["T"] / 1000, price=float(d["p"]), qty=float(d["v"]),
                                side=d["S"].lower(), trade_id=str(d["i"])))
            return out
        if topic.startswith("orderbook."):
            d = m["data"]
            u = d.get("u")
            if u == 1 or m.get("type") == "snapshot":
                self._last_seq.pop("ob", None)
            if not self.check_seq("ob", u):
                return []
            if d.get("b"):
                self._bid = (float(d["b"][0][0]), float(d["b"][0][1]))
            if d.get("a"):
                self._ask = (float(d["a"][0][0]), float(d["a"][0][1]))
            if self._bid[0] and self._ask[0]:
                ets = (m.get("cts") or m.get("ts")) / 1000
                return [Tick(self.name, "bbo", recv_ts, ets, bid=self._bid[0], bid_qty=self._bid[1],
                             ask=self._ask[0], ask_qty=self._ask[1], seq=u)]
        return []

    def check_seq(self, stream, seq):
        # orderbook.1 update ids increase but may skip (level-1 only sees top changes).
        if seq is None:
            return True
        last = self._last_seq.get(stream)
        if last is not None and seq <= last:
            self.status.duplicates += 1
            return False
        self._last_seq[stream] = seq
        return True


async def server_time(client, bases) -> float:
    return int((await get_json(client, bases, "/v5/market/time"))["time"]) / 1000


async def klines(client, bases, symbol: str, start: float, end: float, interval_s: int = 60) -> pd.DataFrame:
    rows, t = [], int(start * 1000)
    while t < end * 1000:
        t1 = min(int(end * 1000), t + 1000 * interval_s * 1000)
        lst = (await get_json(client, bases, "/v5/market/kline", {
            "category": "spot", "symbol": symbol, "interval": INTERVALS[interval_s],
            "start": t, "end": t1 - 1, "limit": 1000}))["result"]["list"]
        rows += [[int(k[0]) / 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), "bybit"] for k in lst]
        t = t1
    df = pd.DataFrame(rows, columns=KLINE_COLUMNS)
    return df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
