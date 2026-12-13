"""Binance spot BTCUSDT connector.

Docs: https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams
      https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints
      https://data.binance.vision (bulk historical aggTrades)
Streams: <symbol>@trade (has E event time, T trade time, consecutive trade ids `t`),
         <symbol>@bookTicker (no event timestamp on spot; `u` = book update id).
The server sends protocol pings; websockets answers them automatically.
"""
from __future__ import annotations

import io
import json
import zipfile

import httpx
import pandas as pd

from ..events import Tick
from ..feeds.websocket_manager import WSFeed
from .base import KLINE_COLUMNS, INTERVAL_NAMES, get_json


class BinanceFeed(WSFeed):
    name = "binance"

    def __init__(self, urls: list[str], on_event, symbol: str = "BTCUSDT", **kw) -> None:
        s = symbol.lower()
        streams = f"{s}@trade/{s}@bookTicker"
        super().__init__([f"{u}?streams={streams}" for u in urls], on_event, **kw)

    def parse(self, raw, recv_ts):
        m = json.loads(raw)
        d = m.get("data", m)
        if d.get("e") == "trade":
            if self.is_dup(("t", d["t"])) or not self.check_seq("trade", int(d["t"])):
                return []
            return [Tick(self.name, "trade", recv_ts, exch_ts=d["T"] / 1000, price=float(d["p"]),
                         qty=float(d["q"]), side="sell" if d["m"] else "buy", trade_id=str(d["t"]),
                         seq=int(d["t"]))]
        if "b" in d and "a" in d and "u" in d:
            return [Tick(self.name, "bbo", recv_ts, None, bid=float(d["b"]), ask=float(d["a"]),
                         bid_qty=float(d["B"]), ask_qty=float(d["A"]), seq=int(d["u"]))]
        return []


async def server_time(client: httpx.AsyncClient, bases: list[str]) -> float:
    return (await get_json(client, bases, "/api/v3/time"))["serverTime"] / 1000


async def klines(client, bases, symbol: str, start: float, end: float, interval_s: int = 60) -> pd.DataFrame:
    rows, t = [], int(start * 1000)
    while t < end * 1000:
        data = await get_json(client, bases, "/api/v3/klines", {
            "symbol": symbol, "interval": INTERVAL_NAMES[interval_s], "startTime": t,
            "endTime": int(end * 1000) - 1, "limit": 1000})
        if not data:
            break
        rows += [[k[0] / 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), "binance"] for k in data]
        t = data[-1][0] + interval_s * 1000
    return pd.DataFrame(rows, columns=KLINE_COLUMNS)


def _ts_seconds(x: pd.Series) -> pd.Series:
    """data.binance.vision switched spot timestamps from ms to microseconds in 2025."""
    x = x.astype("int64")
    return (x / 1e6).where(x > 10 ** 14, x / 1e3)


def parse_aggtrades_zip(content: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        name = z.namelist()[0]
        raw = z.read(name)
    first = raw[:200].decode(errors="ignore").lower()
    header = 0 if "agg_trade_id" in first else None
    df = pd.read_csv(io.BytesIO(raw), header=header)
    df = df.iloc[:, :7]
    df.columns = ["agg_id", "price", "qty", "first_id", "last_id", "ts", "is_buyer_maker"]
    out = pd.DataFrame({
        "exch_ts": _ts_seconds(df["ts"]),
        "price": df["price"].astype(float),
        "qty": df["qty"].astype(float),
        "side": df["is_buyer_maker"].astype(str).str.lower().map({"true": "sell", "false": "buy"}),
        "trade_id": df["agg_id"].astype("int64"),
    })
    out["source"] = "binance"
    return out


async def daily_aggtrades(client: httpx.AsyncClient, symbol: str, day: str) -> pd.DataFrame | None:
    """Tick-level history from data.binance.vision. Returns None if the file is not published."""
    url = f"https://data.binance.vision/data/spot/daily/aggTrades/{symbol}/{symbol}-aggTrades-{day}.zip"
    r = await client.get(url, timeout=120, follow_redirects=True)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return parse_aggtrades_zip(r.content)
