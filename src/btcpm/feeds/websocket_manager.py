"""Resilient WebSocket feed base class.

Provides: URL failover, exponential-backoff reconnection, protocol + application
heartbeats, staleness detection, duplicate detection, sequence-gap accounting,
health status and graceful shutdown. Subclasses implement `subscribe_messages`,
`parse` (pure: raw message -> events) and optionally `app_ping`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable

from websockets.asyncio.client import connect

log = logging.getLogger(__name__)

OnEvent = Callable[[Any], Awaitable[None] | None]


class FeedStatus:
    def __init__(self, name: str) -> None:
        self.name = name
        self.connected = False
        self.url: str | None = None
        self.messages = 0
        self.events = 0
        self.reconnects = 0
        self.connect_failures = 0
        self.seq_gaps = 0
        self.duplicates = 0
        self.parse_errors = 0
        self.last_msg_ts: float | None = None
        self.last_error: str | None = None
        self.connected_since: float | None = None
        self.samples: list[str] = []        # first raw messages that produced no events (diagnostics)

    def is_stale(self, now: float, stale_after: float) -> bool:
        return (not self.connected) or self.last_msg_ts is None or now - self.last_msg_ts > stale_after

    def as_dict(self, now: float, stale_after: float) -> dict:
        d = {k: v for k, v in self.__dict__.items()}
        d["stale"] = self.is_stale(now, stale_after)
        d["age_s"] = None if self.last_msg_ts is None else round(now - self.last_msg_ts, 3)
        return d


class WSFeed:
    name = "base"

    def __init__(self, urls: list[str], on_event: OnEvent, stale_after_s: float = 10.0,
                 reconnect_base_s: float = 1.0, reconnect_max_s: float = 30.0,
                 app_ping_interval_s: float = 15.0, dedup_cache: int = 20000) -> None:
        self.urls = urls
        self.on_event = on_event
        self.stale_after_s = stale_after_s
        self.reconnect_base_s = reconnect_base_s
        self.reconnect_max_s = reconnect_max_s
        self.app_ping_interval_s = app_ping_interval_s
        self.status = FeedStatus(self.name)
        self._seen: OrderedDict = OrderedDict()
        self._dedup_cache = dedup_cache
        self._last_seq: dict[str, int] = {}
        self._ws = None
        self._resubscribe = False

    def request_reconnect(self) -> None:
        """Reconnect immediately (e.g. subscription list changed). Not counted as a failure."""
        self._resubscribe = True
        if self._ws is not None:
            asyncio.ensure_future(self._ws.close())

    # ---- subclass API -------------------------------------------------
    def subscribe_messages(self) -> list[Any]:
        return []

    def parse(self, raw: str | bytes, recv_ts: float) -> list[Any]:
        raise NotImplementedError

    def app_ping(self) -> Any | None:
        return None

    # ---- helpers for subclasses ----------------------------------------
    def is_dup(self, key: Any) -> bool:
        if key in self._seen:
            self.status.duplicates += 1
            return True
        self._seen[key] = None
        if len(self._seen) > self._dedup_cache:
            self._seen.popitem(last=False)
        return False

    def check_seq(self, stream: str, seq: int | None) -> bool:
        """Returns False for duplicate/out-of-order messages; counts gaps."""
        if seq is None:
            return True
        last = self._last_seq.get(stream)
        self._last_seq[stream] = max(seq, last or seq)
        if last is None:
            return True
        if seq <= last:
            self.status.duplicates += 1
            return False
        if seq > last + 1:
            self.status.seq_gaps += 1
        return True

    def reset_seq(self) -> None:
        self._last_seq.clear()

    # ---- run loop ------------------------------------------------------
    async def _send(self, ws, msg: Any) -> None:
        await ws.send(msg if isinstance(msg, str) else json.dumps(msg))

    async def _pinger(self, ws) -> None:
        while True:
            await asyncio.sleep(self.app_ping_interval_s)
            p = self.app_ping()
            if p is not None:
                await self._send(ws, p)

    def ready(self) -> bool:
        """False -> do not connect yet (e.g. nothing to subscribe to)."""
        return True

    async def run(self, stop: asyncio.Event) -> None:
        attempt = 0
        while not stop.is_set():
            if not self.ready():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
                continue
            url = self.urls[attempt % len(self.urls)]
            try:
                async with connect(url, open_timeout=10, ping_interval=20, ping_timeout=20,
                                   max_size=2 ** 23, close_timeout=2) as ws:
                    self._ws = ws
                    self.reset_seq()
                    for m in self.subscribe_messages():
                        await self._send(ws, m)
                    self.status.connected, self.status.url = True, url
                    self.status.connected_since = time.time()
                    if attempt:
                        self.status.reconnects += 1
                    log.info("%s connected %s", self.name, url)
                    pinger = asyncio.create_task(self._pinger(ws))
                    stopper = asyncio.create_task(stop.wait())
                    try:
                        while not stop.is_set():
                            recv = asyncio.create_task(ws.recv())
                            done, _ = await asyncio.wait({recv, stopper}, timeout=self.stale_after_s,
                                                         return_when=asyncio.FIRST_COMPLETED)
                            if stopper in done:
                                recv.cancel()
                                break
                            if not done:
                                recv.cancel()
                                raise TimeoutError(f"no data for {self.stale_after_s}s (stale)")
                            await self.handle_raw(recv.result(), time.time())
                        attempt = 0
                    finally:
                        pinger.cancel()
                        stopper.cancel()
                        self.status.connected = False
            except asyncio.CancelledError:
                raise
            except Exception as e:  # network errors, timeouts, protocol errors
                self.status.connected = False
                if not self._resubscribe:
                    self.status.connect_failures += 1
                    self.status.last_error = f"{type(e).__name__}: {e}"[:300]
                    log.warning("%s error on %s: %s", self.name, url, self.status.last_error)
            if stop.is_set():
                break
            if self._resubscribe:          # requested reconnect: no backoff, same URL
                self._resubscribe = False
                attempt = 0
                continue
            attempt += 1
            delay = min(self.reconnect_max_s, self.reconnect_base_s * 2 ** min(attempt, 6))
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay * (0.5 + random.random() / 2))
            except asyncio.TimeoutError:
                pass
        self._ws = None
        log.info("%s stopped", self.name)

    async def handle_raw(self, raw: str | bytes, recv_ts: float) -> None:
        self.status.messages += 1
        self.status.last_msg_ts = recv_ts
        try:
            events = self.parse(raw, recv_ts)
        except Exception as e:
            self.status.parse_errors += 1
            self.status.last_error = f"parse: {e}"[:300]
            return
        if not events and len(self.status.samples) < 5 and raw not in ("pong", "PONG"):
            self.status.samples.append(str(raw)[:300])
        for ev in events:
            self.status.events += 1
            r = self.on_event(ev)
            if asyncio.iscoroutine(r):
                await r
