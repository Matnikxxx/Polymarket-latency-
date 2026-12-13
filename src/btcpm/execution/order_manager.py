"""Paper order objects and lifecycle (never routed to any exchange)."""
from __future__ import annotations

import itertools
from dataclasses import asdict, dataclass, field

_ids = itertools.count(1)

TERMINAL = {"filled", "cancelled", "expired", "rejected"}


@dataclass
class Order:
    strategy: str
    slug: str
    token: str
    outcome: str                 # "Up" | "Down"
    side: str                    # "buy" | "sell"
    otype: str                   # "market" (IOC with protection limit) | "limit" (GTD)
    shares: float
    limit_price: float
    created_ts: float
    arrive_ts: float             # created + simulated latency: when it reaches the book
    expire_ts: float | None = None
    decision_price: float = 0.0  # price the strategy expected when deciding (slippage ref)
    reason: str = ""
    id: int = field(default_factory=lambda: next(_ids))
    status: str = "pending"      # pending | open | partial | filled | cancelled | expired | rejected
    filled: float = 0.0
    avg_price: float = 0.0
    fees: float = 0.0
    fills: list = field(default_factory=list)   # (ts, shares, price, fee, liquidity)
    meta: dict = field(default_factory=dict)
    done_ts: float | None = None
    reject_reason: str | None = None

    @property
    def remaining(self) -> float:
        return max(0.0, self.shares - self.filled)

    def add_fill(self, ts: float, shares: float, price: float, fee: float, liquidity: str) -> None:
        if shares <= 0:
            return
        self.avg_price = (self.avg_price * self.filled + price * shares) / (self.filled + shares)
        self.filled += shares
        self.fees += fee
        self.fills.append((ts, shares, price, fee, liquidity))
        self.status = "filled" if self.remaining <= 1e-9 else "partial"

    def close(self, status: str, ts: float, reason: str | None = None) -> None:
        if self.status in TERMINAL:
            return
        self.status = "filled" if status == "cancelled" and self.remaining <= 1e-9 else status
        self.done_ts = ts
        if reason:
            self.reject_reason = reason

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Order":
        o = cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        o.fills = [tuple(f) for f in o.fills]
        return o


class OrderManager:
    def __init__(self) -> None:
        self.orders: dict[int, Order] = {}
        self.history: list[dict] = []

    def add(self, o: Order) -> Order:
        self.orders[o.id] = o
        return o

    def active(self) -> list[Order]:
        return [o for o in self.orders.values() if o.status not in TERMINAL]

    def archive_done(self, keep: int = 2000) -> list[Order]:
        done = [o for o in self.orders.values() if o.status in TERMINAL]
        for o in done:
            self.history.append(o.to_dict())
            del self.orders[o.id]
        del self.history[:-keep]
        return done

    def cancel(self, order_id: int, ts: float) -> bool:
        o = self.orders.get(order_id)
        if o and o.status not in TERMINAL:
            o.close("cancelled", ts, "user_cancel")
            return True
        return False
