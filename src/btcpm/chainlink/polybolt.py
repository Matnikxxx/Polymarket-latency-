"""Chainlink BTC/USD via Polymarket PolyBolt (read-only price channel).

Protocol (from the official @polymarket/client 0.23.0 / @polymarket/bindings sources):
  URL   wss://ws-live-v2.polymarket.com/ws
  auth  {"op":"auth","auth":{"apiKey","secret","passphrase"},["chainlink_api_key"],"rid"}
        -> ack {"op":"authed","rid"} | {"op":"error","code":...,"rid"}
  sub   {"op":"subscribe","subscriptions":[{"channel":"price.crypto",
         "filter":{"symbol":"btc/usd","provider":"chainlink"}}],"rid"}
        -> ack {"op":"subscribed","channel","provider","rid"}
  data  {"v":1,"channel":"price.crypto","seq","ts","snapshot"?,"payload":
         {"symbol","source","timestamp","value","full_accuracy_value"} |
         {"symbol","source","data":[{"timestamp","value","full_accuracy_value"}]}}
  ping  text '{"op":"ping"}' every 30 s.

Credentials are Polymarket CLOB L2 API keys derived from a dedicated, unfunded wallet
(see derive_api_creds). This module never places, signs or cancels orders: it only
authenticates the price socket. Credentials are never logged or persisted.

Only payloads whose `source` is "chainlink" become the official reference
(RefTick source "chainlink"); any other source is kept as "polybolt_<source>" and is
never substituted for Chainlink.
"""
from __future__ import annotations

import json
import time

import httpx

from ..events import RefTick
from ..feeds.websocket_manager import WSFeed

CHAIN_ID = 137  # Polygon


def clob_auth_typed_data(address: str, ts: str) -> dict:
    return {
        "types": {"EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                                   {"name": "chainId", "type": "uint256"}],
                  "ClobAuth": [{"name": "address", "type": "address"}, {"name": "timestamp", "type": "string"},
                               {"name": "nonce", "type": "uint256"}, {"name": "message", "type": "string"}]},
        "primaryType": "ClobAuth",
        "domain": {"name": "ClobAuthDomain", "version": "1", "chainId": CHAIN_ID},
        "message": {"address": address, "timestamp": ts, "nonce": 0,
                    "message": "This message attests that I control the given wallet"},
    }


def l1_headers(wallet_key: str, ts: str | None = None) -> dict:
    """CLOB L1 auth headers (EIP-712 "ClobAuth" attestation, as in the official client)."""
    from eth_account import Account
    acct = Account.from_key(wallet_key)
    ts = ts or str(int(time.time()))
    sig = acct.sign_typed_data(full_message=clob_auth_typed_data(acct.address, ts)).signature.hex()
    return {"POLY_ADDRESS": acct.address, "POLY_SIGNATURE": sig if sig.startswith("0x") else "0x" + sig,
            "POLY_TIMESTAMP": ts, "POLY_NONCE": "0"}


def derive_api_creds(wallet_key: str, clob_url: str = "https://clob.polymarket.com",
                     timeout: float = 15.0) -> dict:
    """GET /auth/derive-api-key, falling back to POST /auth/api-key.
    Returns {"key","secret","passphrase"}."""
    headers = l1_headers(wallet_key)
    errors = []
    with httpx.Client(timeout=timeout) as c:
        for method, path in (("GET", "/auth/derive-api-key"), ("POST", "/auth/api-key")):
            r = c.request(method, clob_url + path, headers=headers)
            if r.status_code == 200:
                d = r.json()
                return {"key": d["apiKey"], "secret": d["secret"], "passphrase": d["passphrase"]}
            errors.append(f"{method} {path}: HTTP {r.status_code}")   # status only: body may echo headers
    raise RuntimeError("; ".join(errors))


class PolyBoltFeed(WSFeed):
    name = "chainlink_polybolt"

    def __init__(self, url: str, on_event, creds: dict, symbols: list[str], provider: str | None = "chainlink",
                 **kw) -> None:
        kw.setdefault("app_ping_interval_s", 30.0)
        kw.setdefault("stale_after_s", 60.0)
        super().__init__([url], on_event, **kw)
        self._creds = creds
        self.symbols = symbols or ["btc/usd"]
        self._sym_i = 0
        self.provider = provider
        self._rid = 0
        self.state: dict = {"authed": False, "subscribed": False, "provider_confirmed": None, "symbol": None,
                            "errors": [], "sources": {}}

    def __repr__(self) -> str:          # never expose credentials
        return f"PolyBoltFeed(symbol={self.symbol!r}, provider={self.provider!r})"

    @property
    def symbol(self) -> str:
        return self.symbols[self._sym_i % len(self.symbols)]

    def _next_rid(self) -> str:
        self._rid += 1
        return str(self._rid)

    def subscribe_messages(self):
        self.state["authed"] = self.state["subscribed"] = False
        return [{"op": "auth", "auth": {"apiKey": self._creds["key"], "secret": self._creds["secret"],
                                        "passphrase": self._creds["passphrase"]}, "rid": self._next_rid()}]

    def subscription(self) -> dict:
        f = {"symbol": self.symbol}
        if self.provider:
            f["provider"] = self.provider
        return {"op": "subscribe", "subscriptions": [{"channel": "price.crypto", "filter": f}],
                "rid": self._next_rid()}

    def app_ping(self):
        return '{"op":"ping"}'

    async def handle_raw(self, raw, recv_ts: float) -> None:
        try:
            m = json.loads(raw)
        except (TypeError, ValueError):
            m = None
        op = m.get("op") if isinstance(m, dict) else None
        if op is not None:
            self.status.messages += 1
            self.status.last_msg_ts = recv_ts
            self._on_ack(m)
            if op == "authed" and self._ws is not None:
                await self._send(self._ws, self.subscription())
            return
        await super().handle_raw(raw, recv_ts)

    def _on_ack(self, m: dict) -> None:
        op, code = m.get("op"), m.get("code")
        if op == "authed":
            self.state["authed"] = True
        elif op == "subscribed":
            self.state.update(subscribed=True, provider_confirmed=m.get("provider"), symbol=self.symbol)
        elif op == "error":
            self.state["errors"] = (self.state["errors"] + [{"code": code, "channel": m.get("channel"),
                                                             "symbol": self.symbol, "provider": self.provider}])[-10:]
            self.status.last_error = f"polybolt error: {code}"
            if code == "chainlink_key_required" and self.provider == "chainlink":
                self.provider = None              # default provider; only source=="chainlink" counts as official
                self.request_reconnect()
            elif code == "bad_filter" and self._sym_i + 1 < len(self.symbols):
                self._sym_i += 1
                self.request_reconnect()

    def parse(self, raw, recv_ts):
        m = json.loads(raw)
        if not isinstance(m, dict) or m.get("channel") != "price.crypto":
            return []
        p = m.get("payload") or {}
        if str(p.get("symbol", "")).lower() != self.symbol.lower():
            return []
        source = str(p.get("source", "unknown")).lower()
        self.state["sources"][source] = self.state["sources"].get(source, 0) + 1
        src = "chainlink" if source == "chainlink" else f"polybolt_{source}"
        points = p["data"] if "data" in p else [p]
        out = []
        for d in points:
            v = d.get("full_accuracy_value", d.get("value"))
            if v is None or d.get("timestamp") is None or self.is_dup((src, d["timestamp"])):
                continue
            out.append(RefTick(src, float(v), d["timestamp"] / 1000, recv_ts, "official"))
        return out
