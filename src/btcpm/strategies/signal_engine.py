"""Shared signal framework: BTC move detection, multi-venue confirmation, and per-market
opportunity evaluation against EXECUTABLE Polymarket prices (book sweep, not mid)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..config import StrategyCfg


@dataclass
class MoveSignal:
    direction: int                     # +1 up / -1 down
    leader: str
    leader_ret_bps: float
    confirmations: list[str]
    returns: dict[str, float]
    composite_ret_bps: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Opportunity:
    slug: str
    duration: str
    outcome: str                       # token bought: "Up" | "Down"
    token: str
    direction: int
    fair: float                        # model probability of the bought outcome
    best_ask: float
    vwap: float                        # executable average price for `shares`
    shares_available: float
    spread: float | None
    depth_usd: float
    fee_entry: float                   # per share
    fee_exit: float                    # per share (assumed exit at fair)
    net_edge: float                    # fair - vwap - fees - slippage buffer
    tau: float
    prediction: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def detect_move(engine, p: StrategyCfg) -> tuple[MoveSignal | None, str]:
    now = engine.now
    fresh = engine.fresh_venues()
    rets = {}
    for n in fresh:
        r = engine.venues[n].ret_bps(now, p.move_lookback_s)
        if r is not None:
            rets[n] = r
    if not rets:
        return None, "no_fresh_venues"
    leader = max(rets, key=lambda n: abs(rets[n]))
    lr = rets[leader]
    if abs(lr) < p.move_threshold_bps:
        return None, "no_move"
    d = 1 if lr > 0 else -1
    conf = [n for n, r in rets.items() if r * d >= p.confirm_threshold_bps]
    if len(conf) < p.min_confirmations:
        return None, "unconfirmed"
    comp = engine.composite.series
    a, b = comp.at(now - p.move_lookback_s), comp.at(now)
    cr = 1e4 * (b / a - 1) if a and b else 0.0
    return MoveSignal(d, leader, lr, conf, rets, cr), "ok"


def evaluate_market(engine, m, direction: int, p: StrategyCfg, drift_ret_per_s: float = 0.0,
                    target_shares: float = 50.0) -> tuple[Opportunity | None, str]:
    tau = m.end_ts - engine.now
    if tau < p.min_time_to_expiry_s:
        return None, "too_close_to_expiry"
    if tau > p.max_time_to_expiry_s:
        return None, "too_far_from_expiry"
    if tau < p.late_entry_s and m.resolution_source == "chainlink":
        last = engine.chainlink.last()
        if last is None or engine.now - last[2] > p.live_ref_max_age_s:
            return None, "late_without_live_chainlink"
    pred = engine.predict(m, drift_ret_per_s)
    if pred is None:
        return None, "no_prediction(reference/threshold missing)"
    token, outcome, fair = (m.up_token, "Up", pred.p_up) if direction > 0 else (m.down_token, "Down", pred.p_down)
    book = engine.books.get(token)
    if book is None or not book.initialized or book.best_ask() is None:
        return None, "no_book"
    # fill check: most unconfirmed paper fills came from a book seconds behind the server
    if book.server_lag is not None and book.server_lag > p.max_book_lag_s:
        return None, "book_lagging_server"
    best_ask = book.best_ask()
    filled, vwap = book.sweep("buy", target_shares, limit=min(0.99, best_ask + 0.03))
    if filled <= 0:
        return None, "no_liquidity"
    fe = engine.fee(m.duration, vwap)
    fx = engine.fee(m.duration, min(max(fair, 0.01), 0.99))
    spread = book.spread() or 0.0
    # round trip: entry fee, exit fee, exit spread (sell at bid), slippage buffer
    edge = fair - vwap - fe - fx - spread - engine.s.paper.slippage_buffer
    opp = Opportunity(m.slug, m.duration, outcome, token, direction, fair, best_ask, vwap, filled, book.spread(),
                      book.depth_usd("buy", 0.03), fe, fx, edge, tau, pred.to_dict())
    if fair < p.entry_prob_min:
        return opp, "prob_below_min"
    if vwap > p.max_entry_price:
        return opp, "price_above_max"
    if edge < p.min_net_edge:
        return opp, "edge_below_costs_margin"
    return opp, "ok"
