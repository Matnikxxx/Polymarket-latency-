"""Strategy 2 - latency + momentum.

Same move detector as strategy 1, plus a momentum confirmation filter. Fair value
includes a shrunken momentum drift. After Polymarket reprices (latency captured) it
sells `partial_exit_fraction` and keeps the rest while momentum persists, protected by a
trailing stop, momentum deterioration/reversal exits, hard stop, max hold and expiry
protection. Hard risk limits (RiskManager, kill switch, stops) always take precedence.
"""
from __future__ import annotations

from ..execution.position_manager import Position
from .base_strategy import BaseStrategy
from .signal_engine import MoveSignal


class LatencyMomentumStrategy(BaseStrategy):
    name = "latency_momentum"

    def __init__(self, cfg) -> None:
        super().__init__(cfg)
        self._feat_cache: tuple[float, object] | None = None

    def features(self, now: float):
        if self._feat_cache is None or self._feat_cache[0] != now:
            self._feat_cache = (now, self.engine.momentum_features())
        return self._feat_cache[1]

    def entry_filter(self, move: MoveSignal):
        f = self.features(self.engine.now)
        info = {"score": round(f.score, 3), "features": f.to_dict()}
        if f.reversal:
            return False, "reversal_detected", 0.0, info
        if f.score * move.direction < self.p.momentum_min_score:
            return False, "momentum_too_weak", 0.0, info
        return True, "ok", self.p.drift_shrink * f.drift_ret_per_s, info

    def exit_decision(self, pos: Position, mark: float, fill_shares: float, now: float):
        e, p = self.engine, self.p
        m = e.markets.get(pos.slug)
        f = self.features(now)
        sdir = f.score * pos.direction
        drift = p.drift_shrink * f.drift_ret_per_s
        fair_d = self.fair_side(pos, drift)
        fair_0 = self.fair_side(pos, 0.0)
        if m and m.end_ts - now <= p.expiry_exit_s:
            if fair_0 is not None and fair_0 >= p.hold_to_settlement_prob:
                return None                       # hold to official settlement
            return "expiry_protection", 1.0
        c = self.common_exits(pos, mark, fill_shares, now)
        if c:
            return c
        if pos.peak_mark - pos.avg_price >= p.trailing_stop and pos.peak_mark - mark >= p.trailing_stop:
            return "trailing_stop", 1.0
        if mark - pos.avg_price >= p.profit_target:
            return "profit_target", 1.0
        if f.reversal and f.roc_s * pos.direction <= -p.reversal_bps:
            return "momentum_reversal", 1.0
        if fair_0 is not None and mark >= fair_0 - p.exit_reprice_buffer:
            pos.capture_mark = pos.capture_mark or mark
            if sdir >= p.hold_score and fair_d is not None and fair_d > mark:
                if not pos.partial_done and p.partial_exit_fraction > 0:
                    return "latency_capture_partial", p.partial_exit_fraction
                return None                       # momentum continues: hold remainder
            return "latency_capture", 1.0
        if sdir < p.exit_score and now - pos.opened_ts > p.move_lookback_s:
            return "momentum_deterioration", 1.0
        if fair_d is not None and fair_d < pos.avg_price:
            return "edge_gone", 1.0
        return None
