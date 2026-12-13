"""Optional on-chain Chainlink BTC/USD Data Feed cross-check (Ethereum mainnet).

Proxy 0xF4030086522a5bEEa4988F8cA5B36dbC97BeE88c, latestRoundData() (selector 0xfeaf968c),
8 decimals. Docs: https://docs.chain.link/data-feeds/price-feeds/addresses
IMPORTANT: this push-based feed (deviation/heartbeat triggered) is NOT the Data Streams
product used for Polymarket settlement. It is labelled "onchain_feed" and used only as a
sanity check, never as a settlement value.
"""
from __future__ import annotations

import time

import httpx

from ..events import RefTick

BTC_USD_PROXY = "0xF4030086522a5bEEa4988F8cA5B36dbC97BeE88c"
LATEST_ROUND_DATA = "0xfeaf968c"


def decode_latest_round(hexdata: str) -> tuple[float, float]:
    h = hexdata[2:] if hexdata.startswith("0x") else hexdata
    words = [h[i:i + 64] for i in range(0, len(h), 64)]
    answer = int(words[1], 16)
    if answer >= 2 ** 255:
        answer -= 2 ** 256
    updated_at = int(words[3], 16)
    return answer / 1e8, float(updated_at)


async def onchain_btc_usd(client: httpx.AsyncClient, rpc_url: str) -> RefTick:
    payload = {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
               "params": [{"to": BTC_USD_PROXY, "data": LATEST_ROUND_DATA}, "latest"]}
    r = await client.post(rpc_url, json=payload, timeout=10)
    r.raise_for_status()
    value, updated = decode_latest_round(r.json()["result"])
    return RefTick("onchain_feed", value, updated, time.time(), "official")
