"""Chainlink BTC/USD reference via Polymarket's Real-Time Data Socket (RTDS).

Endpoint: wss://ws-live-data.polymarket.com (public; no auth for crypto prices).
Subscribe: {"action":"subscribe","subscriptions":[
   {"topic":"crypto_prices_chainlink","type":"*","filters":"{\"symbol\":\"btc/usd\"}"},
   {"topic":"crypto_prices","type":"update","filters":"btcusdt"}]}
Update: {"topic":..., "type":"update", "timestamp": <ms send time>,
         "payload": {"symbol":"btc/usd","timestamp":<ms value time>,"value":<float>}}
Keepalive: client sends text "ping" every ~5 s (as the official real-time-data-client does).

`crypto_prices_chainlink` values are the Chainlink Data Streams BTC/USD prices that
Polymarket relays: data_type="official". `crypto_prices` (Binance relay) is stored
separately (source "rtds_binance") and never substituted for Chainlink.
"""
from __future__ import annotations

import json

from ..events import RefTick
from ..feeds.websocket_manager import WSFeed


class RTDSFeed(WSFeed):
    name = "chainlink_rtds"

    def __init__(self, url: str, on_event, symbol: str = "btc/usd", binance_symbol: str = "btcusdt", **kw) -> None:
        kw.setdefault("app_ping_interval_s", 5.0)
        kw.setdefault("stale_after_s", 60.0)       # Chainlink pushes every few seconds; allow gaps
        super().__init__([url], on_event, **kw)
        self.symbol = symbol
        self.binance_symbol = binance_symbol

    def subscribe_messages(self):
        # one message per topic: a rejected topic must not block the other
        return [{"action": "subscribe", "subscriptions": [
                    {"topic": "crypto_prices_chainlink", "type": "*", "filters": json.dumps({"symbol": self.symbol})}]},
                {"action": "subscribe", "subscriptions": [
                    {"topic": "crypto_prices", "type": "update", "filters": self.binance_symbol}]}]

    def app_ping(self):
        return "ping"

    def parse(self, raw, recv_ts):
        if not raw or raw in ("pong", "PONG", "ping"):
            return []
        m = json.loads(raw)
        topic, p = m.get("topic"), m.get("payload") or {}
        if topic == "crypto_prices_chainlink":
            src, want = "chainlink", self.symbol
        elif topic == "crypto_prices":
            src, want = "rtds_binance", self.binance_symbol
        else:
            return []
        if str(p.get("symbol", "")).lower() != want:
            return []
        out = []
        if "data" in p:      # backfill batch delivered on subscribe
            for d in p["data"]:
                if not self.is_dup((src, d["timestamp"])):
                    out.append(RefTick(src, float(d["value"]), d["timestamp"] / 1000, recv_ts, "official"))
        elif "value" in p:
            if not self.is_dup((src, p["timestamp"])):
                out.append(RefTick(src, float(p["value"]), p["timestamp"] / 1000, recv_ts, "official"))
        return out
