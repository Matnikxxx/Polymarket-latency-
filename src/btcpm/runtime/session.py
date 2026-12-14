"""Live PAPER-trading session: feeds -> engine -> paper brokers, with checkpoints.

Runs for a bounded duration (GitHub Actions friendly), restores and persists state,
records every event for high-fidelity backtests, and stops gracefully on SIGINT/SIGTERM,
on the deadline, or when a stop is requested through the control file.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import subprocess
import time
from pathlib import Path

import httpx

from ..chainlink.client import onchain_btc_usd
from ..chainlink.polybolt import PolyBoltFeed, derive_api_creds
from ..chainlink.reference_feed import RTDSFeed
from ..config import Settings
from ..engine import Engine
from ..events import MarketEvent
from ..exchanges import MODULES, build_feeds
from ..execution.position_manager import Account
from ..polymarket.client import PolymarketREST
from ..polymarket.market_data import MarketChannelFeed
from ..polymarket.market_discovery import Market, MarketDiscovery
from ..storage.parquet_store import EventRecorder
from ..storage.state_manager import StateManager, atomic_write_json
from ..strategies import build_strategies
from ..dashboard.snapshot import live_snapshot

log = logging.getLogger(__name__)

TIME_PATHS = {"binance": "/api/v3/time", "coinbase": "/time", "okx": "/api/v5/public/time",
              "bybit": "/v5/market/time", "kraken": "/0/public/Time"}


class LiveSession:
    def __init__(self, settings: Settings, duration_s: float = 3600, record: bool = True,
                 strategies: list[str] | None = None, checkpoint_s: float = 60, monitor_only: bool = False) -> None:
        self.s = settings
        self.duration_s = duration_s
        self.checkpoint_s = checkpoint_s
        self.data = settings.data_path
        self.state = StateManager(self.data)
        self.recorder = EventRecorder(self.data / "recordings") if record and settings.engine.record_events else None
        self.engine = Engine(settings, recorder=self.recorder)
        self.monitor_only = monitor_only
        self.started = time.time()
        self.stop = asyncio.Event()
        self.stop_reason = ""
        strats = {} if monitor_only else build_strategies(settings, strategies)
        for name, st in strats.items():
            saved = self.state.load_strategy(name)
            acct = Account.from_dict(saved["account"]) if saved and saved.get("account") else None
            self.engine.add_strategy(name, st, acct)
            if saved and saved.get("kill", {}).get("tripped"):
                st.risk.kill.tripped = True
                st.risk.kill.reason = saved["kill"].get("reason", "restored")
            if saved:
                st.signal_counts = saved.get("signal_counts", {})
                st.missed = saved.get("missed", 0)
        self.feeds = build_feeds(settings, self.engine.process)
        pm = settings.polymarket
        self.pm_feed = MarketChannelFeed(pm.market_ws_url, self.engine.process)
        self.rtds = RTDSFeed(pm.rtds_ws_url, self.engine.process, settings.chainlink.rtds_symbol)
        self.discovery = MarketDiscovery(pm.gamma_url, pm.durations, pm.lookahead_windows, settings.chainlink.default_twap_seconds)
        self.rest = PolymarketREST(pm.clob_url, pm.gamma_url)
        self.pending_resolution: dict[str, Market] = {}
        self._ptb_noted: set[str] = set()
        self.connectivity: dict = {"started_at": self.started}
        self.polybolt = self._make_polybolt(settings)
        self.fee_rates: dict[str, float | None] = {}

    def _make_polybolt(self, settings) -> PolyBoltFeed | None:
        c = settings.chainlink
        key = os.environ.pop(c.polybolt_key_env, "").strip()   # drop from env: child processes never see it
        if not c.polybolt_enabled or not key:
            self.connectivity["chainlink_polybolt"] = {"ok": False, "reason": "disabled or no wallet key"}
            return None
        try:
            creds = derive_api_creds(key, settings.polymarket.clob_url)
        except Exception as e:      # message carries HTTP status only, never the key or headers
            self.connectivity["chainlink_polybolt"] = {"ok": False, "reason": f"credential derivation failed: {type(e).__name__}: {e}"[:300]}
            log.warning("PolyBolt credential derivation failed: %s", self.connectivity["chainlink_polybolt"]["reason"])
            return None
        finally:
            del key
        self.connectivity["chainlink_polybolt"] = {"ok": True, "reason": "credentials derived"}
        return PolyBoltFeed(c.polybolt_ws_url, self.engine.process, creds, c.polybolt_symbols, c.polybolt_provider)

    # ---- loops ----------------------------------------------------------------------
    async def _timer_loop(self) -> None:
        while not self.stop.is_set():
            self.engine.on_timer(time.time())
            await asyncio.sleep(0.05)

    async def _discovery_loop(self, client: httpx.AsyncClient) -> None:
        # restore markets of open positions so they can be resolved
        for st in self.engine.strategies.values():
            for p in st.account.positions.values():
                if p.slug not in self.engine.markets:
                    d = p.duration
                    try:
                        m = await self.discovery.fetch(client, d, p.slug, p.market_end - {"5m": 300, "15m": 900, "1h": 3600}[d], p.market_end)
                        self.engine.process(MarketEvent(m, time.time()))
                        self.pending_resolution[m.slug] = m
                    except Exception as e:
                        log.warning("restore market %s: %s", p.slug, e)
        while not self.stop.is_set():
            now = time.time()
            try:
                found = await self.discovery.discover(client, now)
                self.connectivity["polymarket_gamma"] = {"ok": True, "markets": len(found), "at": now}
            except Exception as e:
                found = []
                self.connectivity["polymarket_gamma"] = {"ok": False, "error": str(e)[:200], "at": now}
            for m in found:
                known = self.engine.markets.get(m.slug)
                if m.price_to_beat_type == "official" and m.slug not in self._ptb_noted:
                    self._ptb_noted.add(m.slug)
                    self._note_fields("open", m)
                self.engine.process(MarketEvent(m, time.time()))
                if known is None:
                    for tok in (m.up_token, m.down_token):
                        try:
                            self.engine.process(await self.rest.book(client, tok, time.time()))
                            if tok not in self.fee_rates:
                                self.fee_rates[tok] = await self.rest.fee_rate_bps(client, tok)
                        except Exception as e:
                            log.warning("book snapshot %s: %s", tok, e)
            live = [m for m in self.engine.markets.values() if m.end_ts > now - 30 and m.found]
            self.pm_feed.set_assets([t for m in live for t in (m.up_token, m.down_token)])
            for m in self.engine.markets.values():
                if m.end_ts <= now and not m.outcome:
                    self.pending_resolution.setdefault(m.slug, m)
            await self._poll_resolutions(client, now)
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=self.s.polymarket.discovery_interval_s)
            except asyncio.TimeoutError:
                pass

    def _note_fields(self, kind: str, m: Market) -> None:
        """Diagnostic: price fields Gamma returns, and when price-to-beat first appears."""
        d = self.connectivity.setdefault("gamma_price_fields", {"open": [], "resolved": []})
        if len(d[kind]) < 6:
            d[kind].append({"slug": m.slug, "seen_after_start_s": round(time.time() - m.start_ts, 1),
                            "fields": m.extra.get("price_fields", {})})

    async def _poll_resolutions(self, client, now) -> None:
        for slug, m in list(self.pending_resolution.items()):
            if now - m.end_ts > 6 * 3600:
                self.pending_resolution.pop(slug)
                continue
            try:
                r = await self.discovery.fetch(client, m.duration, slug, m.start_ts, m.end_ts)
            except Exception:
                continue
            if r.outcome:
                self._note_fields("resolved", r)
                self.engine.process(MarketEvent(r, time.time()))
                self.pending_resolution.pop(slug)
            elif r.final_price and not m.final_price:     # close known before the outcome: forward it now
                self.engine.process(MarketEvent(r, time.time()))
                self.pending_resolution[slug] = r

    async def _clock_probes(self, client) -> None:
        for name, cfg in self.s.exchanges.items():
            if not cfg.enabled:
                continue
            try:
                t0 = time.time()
                st = await MODULES[name].server_time(client, cfg.rest_urls)
                t1 = time.time()
                self.engine.latency.clock.record_probe(name, st, t0, t1)
                self.connectivity[f"{name}_rest"] = {"ok": True, "rtt_ms": 1000 * (t1 - t0), "skew_ms": 1000 * ((t0 + t1) / 2 - st)}
            except Exception as e:
                self.connectivity[f"{name}_rest"] = {"ok": False, "error": str(e)[:200]}
        if self.s.chainlink.onchain_check:
            try:
                r = await onchain_btc_usd(client, os.environ.get("BTCPM_ETH_RPC_URL", "https://ethereum-rpc.publicnode.com"))
                self.engine.process(r)
                self.connectivity["chainlink_onchain_feed"] = {"ok": True, "value": r.value, "updated_at": r.ref_ts}
            except Exception as e:
                self.connectivity["chainlink_onchain_feed"] = {"ok": False, "error": str(e)[:200]}

    async def _checkpoint_loop(self) -> None:
        while not self.stop.is_set():
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=self.checkpoint_s)
            except asyncio.TimeoutError:
                pass
            self.checkpoint()
            if self._stop_requested():
                self.stop_reason = self.stop_reason or "stop_requested"
                self.stop.set()

    async def _deadline(self) -> None:
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=self.duration_s)
        except asyncio.TimeoutError:
            self.stop_reason = self.stop_reason or "duration_reached"
            self.stop.set()

    def _stop_requested(self) -> bool:
        c = self.state.control()
        if c.get("stop_requested") and c.get("updated_at", 0) > self.started:
            return True
        if os.environ.get("BTCPM_REMOTE_CONTROL") == "1":
            try:
                subprocess.run(["git", "fetch", "-q", "origin", "paper-state"], timeout=20, check=True, capture_output=True)
                out = subprocess.run(["git", "show", "FETCH_HEAD:data/state/control.json"], timeout=10,
                                     capture_output=True, text=True)
                if out.returncode == 0:
                    c = json.loads(out.stdout)
                    return bool(c.get("stop_requested")) and c.get("updated_at", 0) > self.started
            except Exception:
                return False
        return False

    # ---- persistence -------------------------------------------------------------------
    def checkpoint(self) -> None:
        for name, st in self.engine.strategies.items():
            self.state.save_strategy(name, st.state())
            self.state.append_jsonl(f"signals_{name}", st.signals[getattr(st, "_persisted", 0):])
            st._persisted = len(st.signals)
        snap = live_snapshot(self, final=False)
        atomic_write_json(self.data / "state" / "live_snapshot.json", snap)
        if self.recorder:
            self.recorder.flush()
        log.info("checkpoint: events=%s", self.engine.event_counts)

    # ---- main -----------------------------------------------------------------------------
    async def run(self) -> dict:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._on_signal, sig)
            except NotImplementedError:
                pass
        async with httpx.AsyncClient(headers={"User-Agent": "btcpm-paper/1.0"}) as client:
            await self._clock_probes(client)
            tasks = [asyncio.create_task(f.run(self.stop)) for f in self.feeds]
            tasks += [asyncio.create_task(self.pm_feed.run(self.stop)),
                      asyncio.create_task(self._discovery_loop(client)), asyncio.create_task(self._timer_loop()),
                      asyncio.create_task(self._checkpoint_loop()), asyncio.create_task(self._deadline())]
            if self.s.chainlink.rtds_enabled:
                tasks.append(asyncio.create_task(self.rtds.run(self.stop)))
            if self.polybolt is not None:
                tasks.append(asyncio.create_task(self.polybolt.run(self.stop)))
            await self.stop.wait()
            await asyncio.wait(tasks, timeout=10)
            for t in tasks:
                t.cancel()
        return self.finish()

    def _on_signal(self, sig) -> None:
        self.stop_reason = self.stop_reason or f"signal_{signal.Signals(sig).name}"
        self.stop.set()

    def finish(self) -> dict:
        meta = self.recorder.close() if self.recorder else None
        self.checkpoint()
        snap = live_snapshot(self, final=True)
        snap["recording"] = meta
        atomic_write_json(self.data / "state" / "live_snapshot.json", snap)
        summary = {"session_started": self.started, "ended": time.time(), "stop_reason": self.stop_reason,
                   "events": self.engine.event_counts, "recording": meta,
                   "feeds": {f.name: f.status.as_dict(time.time(), f.stale_after_s) for f in self.all_feeds()},
                   "connectivity": self.connectivity}
        hist = self.state.read_jsonl("sessions")
        self.state.append_jsonl("sessions", [summary])
        log.info("session finished (%s); %d previous sessions", self.stop_reason, len(hist))
        return summary

    def all_feeds(self) -> list:
        return ([*self.feeds, self.pm_feed] + ([self.rtds] if self.s.chainlink.rtds_enabled else [])
                + ([self.polybolt] if self.polybolt is not None else []))
