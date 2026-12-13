"""OKX BTC-USDT connector.

Docs: https://www.okx.com/docs-v5/en/#order-book-trading-market-data-ws-trades-channel
      https://www.okx.com/docs-v5/en/#order-book-trading-market-data-ws-order-book-channel (bbo-tbt)
      https://www.okx.com/docs-v5/en/#order-book-trading-market-data-get-candlesticks-history
Keepalive: send text "ping" (<30 s idle), server answers "pong".
"""
from __future__ import annotations

import json

import pandas as pd

from ..events import Tick
from ..feeds.websocket_manager import WSFeed
from .base import KLINE_COLUMNS, get_json

BARS = {60: "1m", 300: "5m", 900: "15m", 3600: "1H"}


class OkxFeed(WSFeed):
    name = "okx"

    def __init__(self, urls, on_event, symbol: str = "BTC-USDT", **kw) -> None:
        kw.setdefault("app_ping_interval_s", 15.0)
        super().__init__(urls, on_event, **kw)
        self.symbol = symbol

    def subscribe_messages(self):
        return [{"op": "subscribe", "args": [{"channel": "trades", "instId": self.symbol},
                                              {"channel": "bbo-tbt", "instId": self.symbol}]}]

    def app_ping(self):
        return "ping"

    def parse(self, raw, recv_ts):
        if raw == "pong":
            return []
        m = json.loads(raw)
        arg, data = m.get("arg", {}), m.get("data")
        if not data:
            return []
        ch, out = arg.get("channel"), []
        if ch == "trades":
            for d in data:
                if self.is_dup(("t", d["tradeId"])):
                    continue
                out.append(Tick(self.name, "trade", recv_ts, int(d["ts"]) / 1000, price=float(d["px"]),
                                qty=float(d["sz"]), side=d["side"], trade_id=d["tradeId"]))
        elif ch == "bbo-tbt":
            for d in data:
                if not d.get("bids") or not d.get("asks"):
                    continue
                if not self.check_seq("bbo", d.get("seqId")):
                    continue
                b, a = d["bids"][0], d["asks"][0]
                out.append(Tick(self.name, "bbo", recv_ts, int(d["ts"]) / 1000, bid=float(b[0]), bid_qty=float(b[1]),
                                ask=float(a[0]), ask_qty=float(a[1]), seq=d.get("seqId")))
        return out

    def check_seq(self, stream, seq):
        # bbo-tbt seqId increases but is not consecutive: only reject non-increasing ids.
        if seq is None:
            return True
        last = self._last_seq.get(stream)
        if last is not None and seq <= last:
            self.status.duplicates += 1
            return False
        self._last_seq[stream] = seq
        return True


async def server_time(client, bases) -> float:
    return int((await get_json(client, bases, "/api/v5/public/time"))["data"][0]["ts"]) / 1000


async def klines(client, bases, symbol: str, start: float, end: float, interval_s: int = 60) -> pd.DataFrame:
    rows, after = [], int(end * 1000)
    while True:
        data = (await get_json(client, bases, "/api/v5/market/history-candles",
                               {"instId": symbol, "bar": BARS[interval_s], "after": after, "limit": 100}))["data"]
        if not data:
            break
        rows += [[int(k[0]) / 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), "okx"] for k in data]
        after = int(data[-1][0])
        if after <= start * 1000:
            break
    df = pd.DataFrame(rows, columns=KLINE_COLUMNS)
    return df[(df.ts >= start) & (df.ts < end)].drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
