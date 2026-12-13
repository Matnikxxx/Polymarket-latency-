"""Strategy 1 - pure latency arbitrage.

Enter when a confirmed BTC move makes the model fair probability of the outcome exceed
its executable ask by more than all-in costs; exit as soon as Polymarket reprices
(bid >= fair - buffer) or any protective condition fires. No momentum assumptions:
fair value uses zero drift.
"""
from __future__ import annotations

from ..execution.position_manager import Position
from .base_strategy import BaseStrategy


class PureLatencyStrategy(BaseStrategy):
    name = "pure_latency"

    def exit_decision(self, pos: Position, mark: float, fill_shares: float, now: float):
        e, p = self.engine, self.p
        m = e.markets.get(pos.slug)
        if m and m.end_ts - now <= p.expiry_exit_s:
            return "expiry_protection", 1.0
        c = self.common_exits(pos, mark, fill_shares, now)
        if c:
            return c
        fair = self.fair_side(pos)
        if mark - pos.avg_price >= p.profit_target:
            return "profit_target", 1.0
        if fair is not None:
            if mark >= fair - p.exit_reprice_buffer:
                pos.capture_mark = pos.capture_mark or mark
                return "repriced", 1.0
            if fair < pos.avg_price:
                return "edge_gone", 1.0
        r = e.composite.series.at(now), e.composite.series.at(now - p.move_lookback_s)
        if r[0] and r[1] and 1e4 * (r[0] / r[1] - 1) * pos.direction <= -p.reversal_bps:
            return "signal_reversal", 1.0
        return None
