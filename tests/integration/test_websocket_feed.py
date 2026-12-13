"""Local mock WebSocket server (deterministic) -> real WSFeed run loop: subscribe, parse,
dedup, drop/reconnect, stale timeout, URL failover and graceful stop. No external network."""
import asyncio
import json

from websockets.asyncio.server import serve

from btcpm.exchanges.coinbase import CoinbaseFeed
from tests.fixtures.messages import coinbase_trade


async def _server(handler):
    srv = await serve(handler, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    return srv, f"ws://127.0.0.1:{port}"


async def _wait(cond, timeout=10.0):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        assert asyncio.get_running_loop().time() < end, "timeout"
        await asyncio.sleep(0.02)


async def test_subscribe_parse_dedup_reconnect_and_stop():
    subs, conns = [], []

    async def handler(ws):
        conns.append(ws)
        subs.append(json.loads(await ws.recv()))
        k = len(conns)
        await ws.send(coinbase_trade(1, tid=f"{k}a"))
        await ws.send(coinbase_trade(2, tid=f"{k}a"))  # duplicate trade id
        await ws.send(coinbase_trade(3, tid=f"{k}b"))
        if len(conns) == 1:
            await ws.close()                            # server drops first connection
            return
        await asyncio.sleep(30)

    srv, url = await _server(handler)
    events = []
    feed = CoinbaseFeed([url], events.append, reconnect_base_s=0.05, stale_after_s=5)
    stop = asyncio.Event()
    task = asyncio.create_task(feed.run(stop))
    await _wait(lambda: feed.status.reconnects >= 1 and len(events) >= 4)
    assert len(events) == 4 and len(subs) == 2            # resubscribed after drop
    assert [e.price for e in events if e.kind == "trade"][:2] == [100000.5, 100000.5]
    assert feed.status.duplicates >= 1
    stop.set()
    await asyncio.wait_for(task, 5)                     # graceful shutdown
    assert not feed.status.connected
    srv.close()


async def test_stale_feed_triggers_reconnect_and_failover():
    hits = []

    async def silent(ws):
        hits.append("silent")
        await ws.recv()
        await asyncio.sleep(30)                         # never sends data -> stale

    srv, url = await _server(silent)
    feed = CoinbaseFeed(["ws://127.0.0.1:1", url], lambda e: None, reconnect_base_s=0.05, stale_after_s=0.3)
    stop = asyncio.Event()
    task = asyncio.create_task(feed.run(stop))
    await _wait(lambda: len(hits) >= 2)
    assert feed.status.connect_failures >= 2
    assert "stale" in feed.status.last_error or "Error" in feed.status.last_error
    stop.set()
    await asyncio.wait_for(task, 5)
    srv.close()
