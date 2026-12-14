"""PolyBolt read-only price feed against a local mock server (no external network):
auth -> subscribe ordering, chainlink-provider fallback, source labelling, no credential
leaks; plus offline check of the ClobAuth signature."""
import asyncio
import json

from websockets.asyncio.server import serve

from btcpm.chainlink.polybolt import PolyBoltFeed, clob_auth_typed_data, l1_headers

CREDS = {"key": "k-123", "secret": "s-SECRET", "passphrase": "p-PASS"}


async def _wait(cond, timeout=10.0):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        assert asyncio.get_running_loop().time() < end, "timeout"
        await asyncio.sleep(0.02)


def _price(source, ts, v, snapshot=False):
    p = ({"symbol": "btc/usd", "source": source, "data": [{"timestamp": ts, "value": v, "full_accuracy_value": str(v)}]}
         if snapshot else {"symbol": "btc/usd", "source": source, "timestamp": ts, "value": v, "full_accuracy_value": str(v)})
    return json.dumps({"v": 1, "channel": "price.crypto", "seq": 1, "ts": ts, "snapshot": snapshot, "payload": p})


async def test_auth_then_subscribe_fallback_and_sources():
    frames = []

    async def handler(ws):
        auth = json.loads(await ws.recv())
        frames.append(auth)
        await ws.send(json.dumps({"op": "authed", "rid": auth["rid"]}))
        sub = json.loads(await ws.recv())
        frames.append(sub)
        f = sub["subscriptions"][0]["filter"]
        if f.get("provider") == "chainlink":           # server demands a Chainlink key
            await ws.send(json.dumps({"op": "error", "code": "chainlink_key_required", "rid": sub["rid"]}))
            await asyncio.sleep(30)
            return
        await ws.send(json.dumps({"op": "subscribed", "channel": "price.crypto", "provider": "chainlink", "rid": sub["rid"]}))
        await ws.send(_price("chainlink", 1_800_000_000_000, 100000.5, snapshot=True))
        await ws.send(_price("chainlink", 1_800_000_001_000, 100001.0))
        await ws.send(_price("binance", 1_800_000_001_000, 100003.0))
        await asyncio.sleep(30)

    srv = await serve(handler, "127.0.0.1", 0)
    url = f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}"
    events = []
    feed = PolyBoltFeed(url, events.append, CREDS, ["btc/usd"], "chainlink", reconnect_base_s=0.05)
    stop = asyncio.Event()
    task = asyncio.create_task(feed.run(stop))
    await _wait(lambda: len(events) >= 3)
    stop.set()
    await asyncio.wait_for(task, 5)
    srv.close()

    assert frames[0]["op"] == "auth" and frames[0]["auth"] == {"apiKey": "k-123", "secret": "s-SECRET", "passphrase": "p-PASS"}
    assert frames[1]["subscriptions"][0] == {"channel": "price.crypto", "filter": {"symbol": "btc/usd", "provider": "chainlink"}}
    assert frames[3]["subscriptions"][0]["filter"] == {"symbol": "btc/usd"}          # fallback: default provider
    assert feed.provider is None and feed.state["subscribed"] and feed.state["errors"][0]["code"] == "chainlink_key_required"
    assert [(e.source, e.value) for e in events] == [("chainlink", 100000.5), ("chainlink", 100001.0),
                                                      ("polybolt_binance", 100003.0)]
    assert events[0].data_type == "official" and events[0].ref_ts == 1_800_000_000.0
    dump = json.dumps({"status": feed.status.as_dict(0, 60), "state": feed.state}, default=str) + repr(feed)
    assert all(v not in dump for v in CREDS.values())                               # no credential leaks


def test_l1_signature_recovers_wallet_address():
    from eth_account import Account
    from eth_account.messages import encode_typed_data
    acct = Account.create()                     # throwaway key, never funded
    h = l1_headers(acct.key.hex(), ts="1800000000")
    msg = encode_typed_data(full_message=clob_auth_typed_data(acct.address, "1800000000"))
    assert Account.recover_message(msg, signature=h["POLY_SIGNATURE"]) == acct.address == h["POLY_ADDRESS"]
    assert h["POLY_NONCE"] == "0" and h["POLY_TIMESTAMP"] == "1800000000"
