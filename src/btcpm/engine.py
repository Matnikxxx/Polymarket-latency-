"""Core event-processing engine shared by live paper trading and backtests.

The same code path runs live (events from WebSocket feeds, wall clock) and in replay
(events from recordings / historical data, replay clock). Event time is always the
local receipt time `recv_ts`, i.e. information is used only once it would have been
available locally (no look-ahead).

Per event:  broker matching up to t  ->  state update  ->  latency monitor  ->
            (throttled) strategy evaluation.
"""
from __future__ import annotations

import logging
import math
from typing import Any

from .chainlink.twap import ReferenceState
from .config import Settings
from .events import BookEvent, MarketEvent, RefTick, Tick
from .execution.paper_broker import PaperBroker, taker_fee
from .execution.position_manager import Account
from .feeds.feed_normalizer import Composite, ExchangeState
from .latency.latency_monitor import LatencyMonitor
from .polymarket.market_discovery import Market
from .polymarket.orderbook import OutcomeBook
from .prediction.momentum_model import MomentumModel
from .prediction.settlement_predictor import SettlementPredictor
from .risk.risk_manager import RiskManager

log = logging.getLogger(__name__)


class VolEstimator:
    """EWMA of squared 1-second composite log returns -> sigma per sqrt(second)."""

    def __init__(self, halflife_s: float = 120.0, floor_bps: float = 0.5) -> None:
        self.hl = halflife_s
        self.floor = floor_bps / 1e4
        self.var: float | None = None
        self.last_t: float | None = None
        self.last_px: float | None = None
        self.history: list[float] = []

    def update(self, now: float, px: float) -> None:
        if self.last_t is None:
            self.last_t, self.last_px = now, px
            return
        dt = now - self.last_t
        if dt < 1.0:
            return
        r2 = math.log(px / self.last_px) ** 2 / dt
        a = 1 - 0.5 ** (dt / self.hl)
        self.var = r2 if self.var is None else self.var + a * (r2 - self.var)
        self.last_t, self.last_px = now, px
        self.history.append(self.sigma)
        del self.history[:-3600]

    @property
    def sigma(self) -> float:
        return max(math.sqrt(self.var) if self.var else self.floor * 2, self.floor)

    def regime(self) -> str:
        h = sorted(self.history)
        if len(h) < 60:
            return "unknown"
        s = self.sigma
        if s <= h[len(h) // 3]:
            return "low"
        return "high" if s >= h[2 * len(h) // 3] else "mid"


class Engine:
    def __init__(self, settings: Settings, strategies: dict[str, Any] | None = None, recorder=None,
                 latency_s: float | None = None) -> None:
        self.s = settings
        self.now = 0.0
        self.venues: dict[str, ExchangeState] = {n: ExchangeState(n) for n in settings.exchanges}
        self.composite = Composite(settings.engine.basis_halflife_s)
        self.composite_px: float | None = None
        self.chainlink = ReferenceState("chainlink")
        self.rtds_binance = ReferenceState("rtds_binance")
        self.books: dict[str, OutcomeBook] = {}
        self.markets: dict[str, Market] = {}
        self.token_market: dict[str, tuple[str, str]] = {}   # token -> (slug, "Up"/"Down")
        self.binance_hour_open: dict[float, float] = {}
        self.vol = VolEstimator(settings.engine.vol_halflife_s, settings.engine.vol_floor_bps_per_sqrt_s)
        self.momentum = MomentumModel()
        self.predictor = SettlementPredictor()
        sl = next(iter(settings.strategies.values()))
        self.latency = LatencyMonitor(lookback_s=sl.move_lookback_s, threshold_bps=sl.move_threshold_bps,
                                      confirm_bps=sl.confirm_threshold_bps)
        self.recorder = recorder
        self.strategies: dict[str, Any] = {}
        self.brokers: dict[str, PaperBroker] = {}
        self.latency_s = settings.paper.order_latency_ms / 1000 if latency_s is None else latency_s
        self._last_eval = 0.0
        self._anchored: set[float] = set()
        self.boundary_px: dict[int, float] = {}   # window end ts -> official Chainlink close
        self.ptb_fills: list[dict] = []           # diagnostic: open filled from previous close
        self.event_counts = {"Tick": 0, "RefTick": 0, "BookEvent": 0, "MarketEvent": 0}
        self.settlement_log: list[dict] = []
        if strategies:
            for name, st in strategies.items():
                self.add_strategy(name, st)

    # ---- wiring --------------------------------------------------------------
    def fee(self, duration: str, price: float, shares: float = 1.0) -> float:
        f = self.s.polymarket.fees.get(duration) or self.s.polymarket.fees["15m"]
        return taker_fee(shares, price, f.rate, f.exponent)

    def add_strategy(self, name: str, strategy, account: Account | None = None, cfg=None) -> None:
        cfg = cfg or self.s.strategies[name]
        acct = account or Account(name, self.s.risk.initial_capital * cfg.capital_fraction)
        broker = PaperBroker(acct, self.books, self.fee, self.latency_s, self.s.polymarket.min_order_shares,
                             self.s.paper.taker_slippage)
        risk = RiskManager(self.s.risk, acct.initial, cfg.stop_loss, cfg.max_hold_s)
        strategy.bind(self, acct, broker, risk)
        self.strategies[name] = strategy
        self.brokers[name] = broker

    # ---- state queries ---------------------------------------------------------
    def fresh_venues(self, now: float | None = None) -> list[str]:
        now = self.now if now is None else now
        lim = self.s.risk.max_feed_staleness_s
        return [n for n, v in self.venues.items() if v.mid.last() and now - v.last_update <= lim]

    def chainlink_age(self) -> float | None:
        """Age of the official Chainlink stream; if absent, 0 while a price-to-beat basis
        anchor is recent enough (reference then reconstructed), else None."""
        last = self.chainlink.last()
        if last is not None:
            return self.now - last[2]
        a, c = self.chainlink.anchor_ts, self.s.chainlink
        if c.anchor_basis_from_price_to_beat and a is not None and self.now - a <= c.max_anchor_age_s:
            return 0.0
        return None

    def active_markets(self) -> list[Market]:
        return [m for m in self.markets.values() if m.found and m.start_ts <= self.now < m.end_ts and not m.closed]

    def book_age(self, m: Market) -> float | None:
        ages = [self.now - self.books[t].last_update for t in (m.up_token, m.down_token)
                if t in self.books and self.books[t].initialized]
        return max(ages) if len(ages) == 2 else None

    def binance_mid(self) -> float | None:
        v = self.venues.get("binance")
        return v.mid.last() if v else None

    def predict(self, m: Market, drift_ret_per_s: float = 0.0):
        bo = self.binance_hour_open.get(m.start_ts)
        _, vs = self.composite.series.window(m.start_ts - 2.0, m.start_ts) if m.price_to_beat is None else (None, None)
        return self.predictor.predict(m, self.now, self.chainlink, self.composite_px, self.vol.sigma,
                                      drift_ret_per_s, self.binance_mid(), bo, vs[-1] if vs else None)

    def momentum_features(self):
        return self.momentum.features(self.now, self.composite.series, self.venues, self.fresh_venues())

    # ---- event processing ------------------------------------------------------
    def process(self, ev) -> None:
        t = ev.recv_ts
        if t > self.now:
            self.now = t
        for b in self.brokers.values():
            if b.om.orders:
                b.process(self.now)
        name = type(ev).__name__
        self.event_counts[name] = self.event_counts.get(name, 0) + 1
        force_eval = False
        if isinstance(ev, Tick):
            self._on_tick(ev)
        elif isinstance(ev, RefTick):
            self._on_ref(ev)
        elif isinstance(ev, BookEvent):
            force_eval = self._on_book(ev)
        elif isinstance(ev, MarketEvent):
            self._on_market(ev.market)
        if self.recorder is not None:
            self.recorder.add(ev)
        self.on_timer(self.now, force_eval)

    def on_timer(self, now: float, force: bool = False) -> None:
        if now > self.now:
            self.now = now
            for b in self.brokers.values():
                if b.om.orders:
                    b.process(self.now)
        for mv in self.latency.new_moves:
            self._attach_move(mv)
        self.latency.new_moves.clear()
        self.latency.tick(self.now, self.composite_px)
        if force or (self.now - self._last_eval) * 1000 >= self.s.engine.eval_interval_ms:
            self._last_eval = self.now
            for st in self.strategies.values():
                st.evaluate(self.now)

    def _on_tick(self, t: Tick) -> None:
        v = self.venues.get(t.source)
        if v is None:
            v = self.venues[t.source] = ExchangeState(t.source)
        v.on_tick(t)
        if t.source == "binance" and t.kind == "trade":
            hour = math.floor((t.exch_ts or t.recv_ts) / 3600) * 3600.0
            if hour not in self.binance_hour_open and (t.exch_ts or t.recv_ts) - hour < 5:
                self.binance_hour_open[hour] = t.price     # first trade of the hour = reconstructed open
        px = self.composite.update(self.venues, self.fresh_venues(), self.now)
        if px:
            self.composite_px = px
            self.vol.update(self.now, px)
        self.latency.on_exchange(t.source, v, t.recv_ts, t.exch_ts, self.vol.regime())

    def _on_ref(self, r: RefTick) -> None:
        if r.source == "chainlink":
            prev = self.chainlink.last()
            comp = self.composite.series.at(r.recv_ts) if self.composite.series.t else None
            self.chainlink.add(r, comp)
            self.latency.on_chainlink(r.value, r.ref_ts, r.recv_ts, prev[1] if prev else None)
        elif r.source == "rtds_binance":
            self.rtds_binance.add(r)

    def _on_book(self, ev: BookEvent) -> bool:
        b = self.books.get(ev.asset_id)
        if b is None:
            b = self.books[ev.asset_id] = OutcomeBook(ev.asset_id)
        changed = b.apply(ev)
        if changed and ev.asset_id in self.token_market:
            slug, _ = self.token_market[ev.asset_id]
            m = self.markets.get(slug)
            if m:
                up = self.books.get(m.up_token)
                dn = self.books.get(m.down_token)
                up_mid = up.mid() if up else None
                self.latency.on_book(slug, up_mid,
                                     lambda d: (up.best_ask() if up else None) if d > 0 else (dn.best_ask() if dn else None),
                                     self.now)
        return changed

    def _anchor_basis(self, m: Market) -> None:
        if (not self.s.chainlink.anchor_basis_from_price_to_beat or m.resolution_source != "chainlink"
                or m.price_to_beat_type != "official" or not m.price_to_beat or m.start_ts in self._anchored
                or self.now < m.start_ts):
            return
        ts, vs = self.composite.series.window(m.start_ts - 2.0, m.start_ts)
        if vs:                                    # we observed the composite at window start
            self._anchored.add(m.start_ts)
            self.chainlink.add_anchor(m.price_to_beat, vs[-1], self.now)

    def _fill_open(self, x: Market) -> None:
        px = self.boundary_px.get(round(x.start_ts))
        # only Chainlink-resolved markets: hourly markets resolve on Binance and keep their own open
        if px is not None and x.resolution_source == "chainlink" and x.price_to_beat_type != "official":
            x.price_to_beat, x.price_to_beat_type = px, "official"
            x.extra["price_to_beat_source"] = "previous_final_price"
            self.ptb_fills = (self.ptb_fills + [{"slug": x.slug, "after_start_s": round(self.now - x.start_ts, 1)}])[-50:]
            self._anchor_basis(x)

    def _on_market(self, m: Market) -> None:
        m = Market.from_dict(m.to_dict())          # never mutate the caller's (replayed) object
        old = self.markets.get(m.slug)
        if old and old.price_to_beat is not None and m.price_to_beat is None:
            m.price_to_beat, m.price_to_beat_type = old.price_to_beat, old.price_to_beat_type
        self.markets[m.slug] = m
        if m.final_price:
            # a window's official close is the next windows' official open (verified live):
            # fill price-to-beat before Gamma publishes it (1.5-4 min late)
            self.boundary_px[round(m.end_ts)] = m.final_price
            for x in list(self.markets.values()):
                if round(x.start_ts) == round(m.end_ts):
                    self._fill_open(x)
        self._fill_open(m)
        self._anchor_basis(m)
        if m.up_token:
            self.token_market[m.up_token] = (m.slug, "Up")
            self.token_market[m.down_token] = (m.slug, "Down")
        if m.outcome:
            self._settle(m, m.outcome, "official_resolution")
        # prune old markets / books
        for k in [k for k in self.boundary_px if k < self.now - 3 * 3600]:
            del self.boundary_px[k]
        for slug in [s for s, x in self.markets.items() if x.end_ts < self.now - 3 * 3600]:
            x = self.markets.pop(slug)
            for tok in (x.up_token, x.down_token):
                self.books.pop(tok, None)
                self.token_market.pop(tok, None)

    def _settle(self, m: Market, outcome: str, reason: str) -> None:
        for name, b in self.brokers.items():
            for tok, payout in ((m.up_token, 1.0 if outcome == "Up" else 0.0),
                                (m.down_token, 1.0 if outcome == "Down" else 0.0)):
                tr = b.settle(tok, payout, self.now, reason)
                if tr:
                    self.settlement_log.append({"slug": m.slug, "outcome": outcome, "reason": reason, "strategy": name})

    def _attach_move(self, mv) -> None:
        mv.composite0 = self.composite_px
        mv.features = self.momentum_features().to_dict()
        for m in self.active_markets():
            up, dn = self.books.get(m.up_token), self.books.get(m.down_token)
            if not up or not up.initialized:
                continue
            pred = self.predict(m)
            side_book = up if mv.direction > 0 else dn
            ask = side_book.best_ask() if side_book else None
            fee = self.fee(m.duration, ask) if ask else 0.0
            self.latency.attach_market(mv, m.slug, m.duration, up.mid(), pred.p_up if pred else None, ask, fee,
                                       m.tick_size, m.end_ts - self.now)

    # ---- snapshot ---------------------------------------------------------------
    def market_view(self) -> list[dict]:
        out = []
        for m in sorted(self.markets.values(), key=lambda x: (x.duration, x.start_ts)):
            if m.end_ts < self.now - 600:
                continue
            up, dn = self.books.get(m.up_token), self.books.get(m.down_token)
            pred = self.predict(m) if m.start_ts <= self.now < m.end_ts else None
            out.append({
                "slug": m.slug, "duration": m.duration, "question": m.question, "start_ts": m.start_ts,
                "end_ts": m.end_ts, "tau": m.end_ts - self.now, "resolution_source": m.resolution_source,
                "twap_seconds": m.twap_seconds, "price_to_beat": m.price_to_beat, "price_to_beat_type": m.price_to_beat_type,
                "up_bid": up.best_bid() if up else None, "up_ask": up.best_ask() if up else None,
                "down_bid": dn.best_bid() if dn else None, "down_ask": dn.best_ask() if dn else None,
                "up_depth_usd": up.depth_usd("buy", 0.03) if up else None,
                "down_depth_usd": dn.depth_usd("buy", 0.03) if dn else None,
                "spread": up.spread() if up else None, "volume": m.volume, "liquidity": m.liquidity,
                "active": m.active, "closed": m.closed, "accepting_orders": m.accepting_orders, "outcome": m.outcome,
                "prediction": pred.to_dict() if pred else None,
            })
        return out
