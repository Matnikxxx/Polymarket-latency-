"""Polymarket public REST client (read-only; no order endpoints are implemented).

CLOB (https://clob.polymarket.com): GET /book?token_id, GET /fee-rate?token_id (base_fee bps),
GET /prices-history?market=<token>&startTs&endTs&fidelity=<minutes>, GET /time.
Gamma (https://gamma-api.polymarket.com): GET /events?slug, GET /markets?slug.
"""
from __future__ import annotations

import httpx

from ..events import BookEvent
from ..exchanges.base import get_json
from ..feeds.timestamp_manager import ms


class PolymarketREST:
    def __init__(self, clob_url: str, gamma_url: str) -> None:
        self.clob = [clob_url]
        self.gamma = [gamma_url]

    async def book(self, client: httpx.AsyncClient, token_id: str, recv_ts: float) -> BookEvent:
        d = await get_json(client, self.clob, "/book", {"token_id": token_id})
        lv = lambda xs: [(float(x["price"]), float(x["size"])) for x in xs or []]
        return BookEvent(token_id, "snapshot", recv_ts, ms(d.get("timestamp")), bids=lv(d.get("bids")),
                         asks=lv(d.get("asks")), hash=d.get("hash"), tick_size=float(d.get("tick_size") or 0.01))

    async def fee_rate_bps(self, client: httpx.AsyncClient, token_id: str) -> float | None:
        try:
            d = await get_json(client, self.clob, "/fee-rate", {"token_id": token_id}, retries=2)
            return float(d.get("base_fee") or d.get("fee_rate_bps") or 0)
        except Exception:
            return None

    async def prices_history(self, client: httpx.AsyncClient, token_id: str, start: float, end: float,
                             fidelity_min: int = 1) -> list[dict]:
        d = await get_json(client, self.clob, "/prices-history",
                           {"market": token_id, "startTs": int(start), "endTs": int(end), "fidelity": fidelity_min})
        return d.get("history", [])

    async def server_time(self, client: httpx.AsyncClient) -> float:
        d = await get_json(client, self.clob, "/time")
        return float(d) if not isinstance(d, dict) else float(d.get("time", 0))
