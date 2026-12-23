"""Strategy base: position management loop, entry pipeline through RiskManager, signal log."""
from __future__ import annotations

import time
from typing import Any

from ..config import StrategyCfg
from ..execution.order_manager import Order
from ..execution.paper_broker import PaperBroker
from ..execution.position_manager import Account, Position
from ..risk.risk_manager import RiskManager
from .signal_engine import MoveSignal, Opportunity, detect_move, evaluate_market


class BaseStrategy:
    name = "base"

    def __init__(self, cfg: StrategyCfg) -> None:
        self.p = cfg
        self.engine: Any = None
        self.account: Account | None = None
        self.broker: PaperBroker | None = None
        self.risk: RiskManager | None = None
        self.signals: list[dict] = []
        self.signal_counts: dict[str, int] = {}
        self._last_log: dict[tuple, float] = {}
        self._reentry_block: dict[str, float] = {}
        self.missed: int = 0
        self.last_move: dict | None = None

    def bind(self, engine, account: Account, broker: PaperBroker, risk: RiskManager) -> None:
        self.engine, self.account, self.broker, self.risk = engine, account, broker, risk

    # ---- hooks for subclasses ------------------------------------------------------
    def entry_filter(self, move: MoveSignal) -> tuple[bool, str, float, dict]:
        """Returns (ok, reason, drift_ret_per_s, extra_info)."""
        return True, "ok", 0.0, {}

    def exit_decision(self, pos: Position, mark: float, fill_shares: float, now: float) -> tuple[str, float] | None:
        raise NotImplementedError

    # ---- main loop --------------------------------------------------------------------
    def evaluate(self, now: float) -> None:
        e, acct = self.engine, self.account
        self._update_marks(now)
        self.risk.check_account(acct, now)
        self._manage_positions(now)
        acct.mark_equity(now)
        if self.risk.kill.tripped:
            return
        move, why = detect_move(e, self.p)
        if move is None:
            return
        self.last_move = {"t": now, **move.to_dict()}
        if self.p.reversal_pause_s and any(t["exit_reason"] == "signal_reversal" and now - t["exit_ts"] < self.p.reversal_pause_s
                                           for t in acct.trades[-50:]):
            self.signal_counts["reversal_pause"] = self.signal_counts.get("reversal_pause", 0) + 1
            return
        ok, reason, drift, info = self.entry_filter(move)
        for m in e.active_markets():
            if m.resolution_source == "unknown":
                continue
            key = (m.slug, move.direction)
            if not ok:
                self._log(now, key, move, None, f"filter:{reason}", info)
                continue
            if any(p.slug == m.slug for p in acct.positions.values()) or any(
                    o.slug == m.slug and o.side == "buy" for o in self.broker.om.active()):
                continue
            if now < self._reentry_block.get(m.slug, 0):
                continue
            opp, r = evaluate_market(e, m, move.direction, self.p, drift)
            if r != "ok":
                self._log(now, key, move, opp, r, info)
                continue
            needs_cl = m.resolution_source == "chainlink"
            health = self.risk.feed_health(len(e.fresh_venues()), e.chainlink_age(), e.book_age(m), needs_cl)
            dec = self.risk.check_entry(acct, m.slug, opp.vwap, opp.spread, opp.depth_usd, opp.shares_available,
                                        opp.net_edge, opp.fee_entry, health)
            if not dec.ok:
                if dec.reason == "edge_below_min" and opp.net_edge > 0:
                    self.missed += 1
                self._log(now, key, move, opp, f"risk:{dec.reason}", info)
                continue
            self._enter(now, m, move, opp, dec.shares, info)

    def _enter(self, now: float, m, move: MoveSignal, opp: Opportunity, shares: float, info: dict) -> None:
        limit = min(0.99, opp.vwap + 0.02)
        o = Order(self.name, m.slug, opp.token, opp.outcome, "buy", "market", shares, limit, now, now,
                  decision_price=opp.vwap, reason=f"{self.name}:move {move.leader} {move.leader_ret_bps:+.1f}bps",
                  meta={"duration": m.duration})
        tmpl = Position(self.name, m.slug, opp.token, opp.outcome, m.duration, m.end_ts, 0, 0, now,
                        entry_reason=o.reason, entry_fair=opp.fair, entry_edge=opp.net_edge, direction=move.direction,
                        meta={"vol_regime": self.engine.vol.regime(), "leader": move.leader,
                              "confirmations": len(move.confirmations), "tau_entry": opp.tau,
                              "momentum_score": info.get("score")})
        self.broker.submit(o, now, tmpl)
        self._reentry_block[m.slug] = now + 2 * self.p.move_lookback_s + 5
        self._log(now, (m.slug, move.direction), move, opp, "entered" if o.status != "rejected" else f"order:{o.reject_reason}",
                  info, force=True)

    def _update_marks(self, now: float) -> None:
        for tok, p in self.account.positions.items():
            b = self.engine.books.get(tok)
            if b and b.initialized:
                filled, vwap = b.sweep("sell", p.shares)
                if filled > 0:
                    self.account.marks[tok] = vwap if filled >= p.shares - 1e-9 else (vwap * filled) / p.shares
                    p.peak_mark = max(p.peak_mark, self.account.marks[tok])

    def _manage_positions(self, now: float) -> None:
        e = self.engine
        for tok, pos in list(self.account.positions.items()):
            if any(o.token == tok and o.side == "sell" for o in self.broker.om.active()):
                continue
            m = e.markets.get(pos.slug)
            if m is not None and now >= m.end_ts:
                pos.status = "awaiting_resolution"
                continue
            if self.risk.kill.tripped and self.risk.kill.flatten:
                self._exit(now, pos, 1.0, f"risk_exit:{self.risk.kill.reason}")
                continue
            b = e.books.get(tok)
            if not b or not b.initialized or b.best_bid() is None:
                continue
            fill_shares, mark = b.sweep("sell", pos.shares)
            dec = self.exit_decision(pos, mark, fill_shares, now)
            if dec:
                self._exit(now, pos, dec[1], dec[0])

    def _exit(self, now: float, pos: Position, fraction: float, reason: str) -> None:
        b = self.engine.books.get(pos.token)
        bid = b.best_bid() if b else None
        if bid is None:
            return
        shares = pos.shares if fraction >= 0.999 else max(round(pos.shares * fraction, 2), 0)
        if shares <= 0:
            return
        o = Order(self.name, pos.slug, pos.token, pos.outcome, "sell", "market", shares, max(0.01, bid - 0.05), now, now,
                  decision_price=bid, reason=reason, meta={"duration": pos.duration})
        self.broker.submit(o, now)
        if fraction < 0.999:
            pos.partial_done = True

    # ---- helpers ------------------------------------------------------------------
    def fair_side(self, pos: Position, drift: float = 0.0) -> float | None:
        m = self.engine.markets.get(pos.slug)
        if m is None:
            return None
        pr = self.engine.predict(m, drift)
        if pr is None:
            return None
        return pr.p_up if pos.outcome == "Up" else pr.p_down

    def common_exits(self, pos: Position, mark: float, fill_shares: float, now: float) -> tuple[str, float] | None:
        e, p = self.engine, self.p
        m = e.markets.get(pos.slug)
        if len(e.fresh_venues()) < self.risk.cfg.min_healthy_exchanges:
            return "stale_data_exit", 1.0
        if fill_shares < pos.shares * 0.5:
            return "liquidity_exit", 1.0
        loss = pos.avg_price - mark
        in_grace = now - pos.opened_ts < p.stop_grace_s
        if loss >= (2 * p.stop_loss if in_grace else p.stop_loss):
            return "stop_loss", 1.0
        if now - pos.opened_ts >= self.risk.max_hold_s:
            return "max_hold", 1.0
        return None

    def _log(self, now: float, key: tuple, move: MoveSignal, opp: Opportunity | None, outcome: str, info: dict,
             force: bool = False) -> None:
        self.signal_counts[outcome] = self.signal_counts.get(outcome, 0) + 1
        if not force and now - self._last_log.get((key, outcome), -1e9) < 2.0:
            return
        self._last_log[(key, outcome)] = now
        self.signals.append({
            "ts": now, "strategy": self.name, "slug": key[0], "direction": move.direction, "leader": move.leader,
            "leader_ret_bps": round(move.leader_ret_bps, 2), "confirmations": len(move.confirmations),
            "outcome": outcome, "fair": opp.fair if opp else None, "ask": opp.best_ask if opp else None,
            "vwap": opp.vwap if opp else None, "net_edge": opp.net_edge if opp else None,
            "tau": opp.tau if opp else None, "momentum_score": info.get("score"),
        })
        del self.signals[:-3000]

    # ---- persistence -----------------------------------------------------------------
    def state(self) -> dict:
        return {"name": self.name, "account": self.account.to_dict(), "kill": self.risk.kill.to_dict(),
                "signal_counts": self.signal_counts, "missed": self.missed,
                "open_orders": self.broker.open_orders(), "order_history": self.broker.om.history[-500:],
                "rejections": self.risk.rejections, "saved_wall": time.time()}
