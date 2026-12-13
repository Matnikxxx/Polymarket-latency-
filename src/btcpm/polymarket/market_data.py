"""Polymarket CLOB public market-channel WebSocket.

Endpoint: wss://ws-subscriptions-clob.polymarket.com/ws/market
Subscribe: {"assets_ids": [...], "type": "market"}; keepalive: text "PING" (~10 s) -> "PONG".
Event types handled: book (full snapshot), price_change (both the current
`price_changes[]` format and the legacy `changes[]` format), last_trade_price,
tick_size_change. Server timestamps are milliseconds.
Subscription changes are applied by reconnecting (fresh `book` snapshots follow).
"""
from __future__ import annotations

import json

from ..events import BookEvent
from ..feeds.timestamp_manager import ms
from ..feeds.websocket_manager import WSFeed


def _levels(xs) -> list[tuple[float, float]]:
    return [(float(x["price"]), float(x["size"])) for x in xs or []]


class MarketChannelFeed(WSFeed):
    name = "polymarket"

    def __init__(self, url: str, on_event, **kw) -> None:
        kw.setdefault("app_ping_interval_s", 10.0)
        kw.setdefault("stale_after_s", 60.0)       # quiet markets can be silent; PONGs keep it fresh
        super().__init__([url], on_event, **kw)
        self.assets: list[str] = []

    def set_assets(self, assets: list[str]) -> None:
        assets = sorted(set(a for a in assets if a))
        if assets != self.assets:
            self.assets = assets
            self.request_reconnect()

    def ready(self) -> bool:
        return bool(self.assets)          # the server closes (1008) a connection with no assets

    def subscribe_messages(self):
        return [{"assets_ids": self.assets, "type": "market"}] if self.assets else []

    def app_ping(self):
        return "PING"

    def parse(self, raw, recv_ts):
        if raw in ("PONG", "pong"):
            return []
        m = json.loads(raw)
        items = m if isinstance(m, list) else [m]
        out: list[BookEvent] = []
        for d in items:
            et = d.get("event_type")
            ts = ms(d.get("timestamp"))
            if et == "book":
                out.append(BookEvent(d["asset_id"], "snapshot", recv_ts, ts, bids=_levels(d.get("bids") or d.get("buys")),
                                     asks=_levels(d.get("asks") or d.get("sells")), hash=d.get("hash")))
            elif et == "price_change":
                if "price_changes" in d:
                    by_asset: dict[str, list] = {}
                    for c in d["price_changes"]:
                        by_asset.setdefault(c["asset_id"], []).append((c["side"], float(c["price"]), float(c["size"])))
                    out += [BookEvent(a, "delta", recv_ts, ts, changes=ch) for a, ch in by_asset.items()]
                else:
                    out.append(BookEvent(d["asset_id"], "delta", recv_ts, ts,
                                         changes=[(c["side"], float(c["price"]), float(c["size"])) for c in d.get("changes", [])]))
            elif et == "last_trade_price":
                out.append(BookEvent(d["asset_id"], "trade", recv_ts, ts, trade_price=float(d["price"]),
                                     trade_size=float(d.get("size") or 0), trade_side=d.get("side")))
            elif et == "tick_size_change":
                out.append(BookEvent(d["asset_id"], "tick_size", recv_ts, ts, tick_size=float(d["new_tick_size"])))
        return out
