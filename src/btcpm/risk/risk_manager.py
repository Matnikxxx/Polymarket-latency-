"""Risk manager: enforced independently of strategy logic.

Every entry must pass `check_entry`; strategies cannot bypass it (the engine only
submits orders returned by it). `check_account` runs on every evaluation and trips the
kill switch on daily-loss / drawdown breaches. Feed health gates both entries and
(for stale data) triggers protective exits.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import RiskCfg
from ..execution.position_manager import Account
from .emergency_controls import KillSwitch
from .position_sizing import size_shares


@dataclass
class FeedHealth:
    healthy_exchanges: int
    chainlink_age_s: float | None
    book_age_s: float | None
    ok: bool
    reason: str = ""


@dataclass
class EntryDecision:
    ok: bool
    reason: str
    shares: float = 0.0


class RiskManager:
    def __init__(self, cfg: RiskCfg, capital: float, stop_loss: float, max_hold_s: float) -> None:
        self.cfg = cfg
        self.capital = capital
        self.stop_loss = stop_loss
        self.max_hold_s = min(max_hold_s, cfg.max_holding_s)
        self.kill = KillSwitch()
        self.rejections: dict[str, int] = {}

    def feed_health(self, healthy_exchanges: int, chainlink_age: float | None, book_age: float | None,
                    needs_chainlink: bool) -> FeedHealth:
        c = self.cfg
        if healthy_exchanges < c.min_healthy_exchanges:
            return FeedHealth(healthy_exchanges, chainlink_age, book_age, False, "insufficient_exchange_feeds")
        if needs_chainlink and (chainlink_age is None or chainlink_age > max(30.0, 6 * c.max_feed_staleness_s)):
            return FeedHealth(healthy_exchanges, chainlink_age, book_age, False, "chainlink_stale")
        if book_age is None or book_age > 12 * c.max_feed_staleness_s:
            return FeedHealth(healthy_exchanges, chainlink_age, book_age, False, "polymarket_book_stale")
        return FeedHealth(healthy_exchanges, chainlink_age, book_age, True)

    def check_account(self, acct: Account, now: float) -> None:
        if acct.daily_loss_pct() >= self.cfg.max_daily_loss_pct:
            self.kill.trip(f"daily_loss {acct.daily_loss_pct():.2f}%", now, flatten=True)
        if acct.drawdown_pct() >= self.cfg.max_drawdown_pct:
            self.kill.trip(f"drawdown {acct.drawdown_pct():.2f}%", now, flatten=True)

    def _reject(self, reason: str) -> EntryDecision:
        self.rejections[reason] = self.rejections.get(reason, 0) + 1
        return EntryDecision(False, reason)

    def check_entry(self, acct: Account, slug: str, price: float, spread: float | None, depth_usd: float,
                    depth_shares: float, net_edge: float, fee_per_share: float, health: FeedHealth) -> EntryDecision:
        c = self.cfg
        if self.kill.tripped:
            return self._reject(f"kill_switch:{self.kill.reason}")
        if not health.ok:
            return self._reject(f"feed:{health.reason}")
        if len(acct.positions) >= c.max_simultaneous_positions:
            return self._reject("max_positions")
        if spread is None or spread > c.max_spread:
            return self._reject("spread_too_wide")
        if depth_usd < c.min_book_liquidity_usd:
            return self._reject("insufficient_liquidity")
        if net_edge < c.min_expected_net_edge:
            return self._reject("edge_below_min")
        cap = c.max_exposure_per_market_usd - acct.exposure(slug)
        if cap <= 0:
            return self._reject("market_exposure_cap")
        shares = size_shares(acct.equity(), price, c.max_risk_per_trade_pct, c.max_position_usd, self.stop_loss,
                             acct.available(), depth_shares, fee_per_share, remaining_market_capacity_usd=cap)
        if shares <= 0:
            return self._reject("size_below_minimum")
        return EntryDecision(True, "ok", shares)
