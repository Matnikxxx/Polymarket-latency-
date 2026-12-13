"""Virtual account, positions and PnL for one strategy (paper only)."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field


@dataclass
class Position:
    strategy: str
    slug: str
    token: str
    outcome: str
    duration: str
    market_end: float
    shares: float
    avg_price: float
    opened_ts: float
    entry_fees: float = 0.0
    entry_reason: str = ""
    entry_fair: float = 0.0
    entry_edge: float = 0.0
    direction: int = 1
    peak_mark: float = 0.0
    capture_mark: float | None = None      # mark when latency repricing first observed
    partial_done: bool = False
    exits: list = field(default_factory=list)
    realized: float = 0.0
    status: str = "open"                   # open | awaiting_resolution | closed
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Position":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class Account:
    def __init__(self, strategy: str, initial: float) -> None:
        self.strategy = strategy
        self.initial = initial
        self.cash = initial
        self.reserved = 0.0
        self.positions: dict[str, Position] = {}     # token -> position
        self.realized_pnl = 0.0
        self.fees_paid = 0.0
        self.slippage_cost = 0.0
        self.trades: list[dict] = []
        self.equity_curve: list[tuple[float, float]] = []
        self.peak_equity = initial
        self.day = ""
        self.day_start_equity = initial
        self.marks: dict[str, float] = {}             # token -> latest executable bid (for unrealized)

    # -- valuation ----------------------------------------------------------------
    def unrealized(self) -> float:
        return sum(p.shares * self.marks.get(t, p.avg_price) - p.shares * p.avg_price for t, p in self.positions.items())

    def position_value(self) -> float:
        return sum(p.shares * self.marks.get(t, p.avg_price) for t, p in self.positions.items())

    def equity(self) -> float:
        return self.cash + self.position_value()

    def available(self) -> float:
        return self.cash - self.reserved

    def exposure(self, slug: str | None = None) -> float:
        return sum(p.shares * p.avg_price for p in self.positions.values() if slug is None or p.slug == slug)

    def mark_equity(self, now: float, force: bool = False) -> float:
        eq = self.equity()
        self.peak_equity = max(self.peak_equity, eq)
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        if day != self.day:
            self.day, self.day_start_equity = day, eq
        if force or not self.equity_curve or now - self.equity_curve[-1][0] >= 5:
            self.equity_curve.append((now, eq))
            if len(self.equity_curve) > 20000:
                self.equity_curve = self.equity_curve[::2]
        return eq

    def drawdown_pct(self) -> float:
        return 100 * (1 - self.equity() / self.peak_equity) if self.peak_equity > 0 else 0.0

    def daily_loss_pct(self) -> float:
        return 100 * (1 - self.equity() / self.day_start_equity) if self.day_start_equity > 0 else 0.0

    # -- fills ----------------------------------------------------------------------
    def apply_buy(self, pos_template: Position, shares: float, price: float, fee: float, ts: float) -> Position:
        cost = shares * price + fee
        self.cash -= cost
        self.fees_paid += fee
        p = self.positions.get(pos_template.token)
        if p is None:
            p = pos_template
            p.shares, p.avg_price, p.entry_fees, p.opened_ts = shares, price, fee, ts
            p.peak_mark = price
            self.positions[p.token] = p
        else:
            p.avg_price = (p.avg_price * p.shares + price * shares) / (p.shares + shares)
            p.shares += shares
            p.entry_fees += fee
        return p

    def apply_sell(self, token: str, shares: float, price: float, fee: float, ts: float, reason: str,
                   extra: dict | None = None) -> dict | None:
        p = self.positions.get(token)
        if p is None or shares <= 0:
            return None
        shares = min(shares, p.shares)
        entry_fee_part = p.entry_fees * shares / p.shares
        pnl = shares * (price - p.avg_price) - fee - entry_fee_part
        self.cash += shares * price - fee
        self.fees_paid += fee
        self.realized_pnl += pnl
        p.entry_fees -= entry_fee_part
        p.shares -= shares
        p.realized += pnl
        p.exits.append((ts, shares, price, fee, reason))
        # attribution: profit up to the mark at which latency repricing was first seen is
        # "latency"; anything gained or lost after that point is "momentum".
        if p.capture_mark is not None:
            latency_part = shares * (p.capture_mark - p.avg_price) - fee - entry_fee_part
        else:
            latency_part = pnl
        tr = {
            "strategy": self.strategy, "slug": p.slug, "outcome": p.outcome, "duration": p.duration,
            "entry_ts": p.opened_ts, "exit_ts": ts, "hold_s": ts - p.opened_ts, "shares": shares,
            "entry_price": p.avg_price, "exit_price": price, "fees": fee + entry_fee_part, "pnl": pnl,
            "return_pct": 100 * pnl / (shares * p.avg_price) if p.avg_price else 0.0,
            "exit_reason": reason, "entry_reason": p.entry_reason, "entry_fair": p.entry_fair,
            "entry_edge": p.entry_edge, "direction": p.direction,
            "latency_pnl": latency_part, "momentum_pnl": pnl - latency_part,
            "hour_utc": time.gmtime(p.opened_ts).tm_hour, **(p.meta or {}), **(extra or {}),
        }
        self.trades.append(tr)
        if p.shares <= 1e-9:
            p.status = "closed"
            del self.positions[token]
            self.marks.pop(token, None)
        return tr

    # -- persistence ------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {"strategy": self.strategy, "initial": self.initial, "cash": self.cash, "reserved": 0.0,
                "positions": {k: v.to_dict() for k, v in self.positions.items()}, "realized_pnl": self.realized_pnl,
                "fees_paid": self.fees_paid, "slippage_cost": self.slippage_cost, "trades": self.trades,
                "equity_curve": self.equity_curve, "peak_equity": self.peak_equity, "day": self.day,
                "day_start_equity": self.day_start_equity, "marks": self.marks}

    @classmethod
    def from_dict(cls, d: dict) -> "Account":
        a = cls(d["strategy"], d["initial"])
        for k in ("cash", "realized_pnl", "fees_paid", "slippage_cost", "peak_equity", "day", "day_start_equity"):
            setattr(a, k, d.get(k, getattr(a, k)))
        a.positions = {k: Position.from_dict(v) for k, v in d.get("positions", {}).items()}
        a.trades = d.get("trades", [])
        a.equity_curve = [tuple(x) for x in d.get("equity_curve", [])]
        a.marks = d.get("marks", {})
        return a
