"""Paper broker: simulates Polymarket CLOB execution against real (live or recorded) books.

PAPER ONLY. There is no code path that signs, submits or routes an order anywhere.

Execution model
* An order reaches the book at arrive_ts = created_ts + order_latency. It is matched
  against the book as it exists at that moment (price may have moved meanwhile).
* Market orders are IOC with a protection limit: they walk book levels up to the limit;
  whatever is not available is cancelled (partial fills are normal).
* Limit orders take any marketable liquidity on arrival, then rest until expiry. A resting
  order fills only when the opposite best price trades THROUGH it (strictly better), at its
  own price, without queue priority assumptions (conservative), as maker (no fee).
* Taker fee per Polymarket docs: fee = shares * rate * (p * (1 - p)) ** exponent.
* Orders below the market minimum size are rejected.
* Each strategy is simulated as if it were alone in the book (liquidity is not shared).
"""
from __future__ import annotations

from typing import Callable

from ..polymarket.orderbook import OutcomeBook
from .order_manager import Order, OrderManager
from .position_manager import Account, Position


def taker_fee(shares: float, price: float, rate: float, exponent: float = 1.0) -> float:
    return shares * rate * (price * (1 - price)) ** exponent


class PaperBroker:
    def __init__(self, account: Account, books: dict[str, OutcomeBook], fee_fn: Callable[[str, float, float], float],
                 latency_s: float = 0.3, min_shares: float = 5.0, taker_slippage: float = 0.0) -> None:
        self.account = account
        self.books = books
        self.fee_fn = fee_fn            # (duration, price, shares) -> fee
        self.latency_s = latency_s
        self.min_shares = min_shares
        self.taker_slippage = taker_slippage
        self.om = OrderManager()
        self.pending_pos: dict[int, Position] = {}
        self.fill_log: list[dict] = []
        self.on_trade: Callable[[dict], None] | None = None

    # ---- submission --------------------------------------------------------
    def submit(self, o: Order, now: float, position_template: Position | None = None) -> Order:
        o.arrive_ts = now + self.latency_s
        if o.shares < self.min_shares - 1e-9 and o.side == "buy":
            o.close("rejected", now, f"below_min_size({self.min_shares})")
            self.om.add(o)
            return o
        if o.side == "buy":
            need = o.shares * o.limit_price + self.fee_fn(o.meta.get("duration", "15m"), o.limit_price, o.shares)
            if need > self.account.available() + 1e-9:
                o.close("rejected", now, "insufficient_cash")
                self.om.add(o)
                return o
            self.account.reserved += need
            o.meta["reserved"] = need
            o.meta["reserved_per_share"] = need / o.shares
            if position_template is not None:
                self.pending_pos[o.id] = position_template
        else:
            p = self.account.positions.get(o.token)
            if p is None:
                o.close("rejected", now, "no_position")
                self.om.add(o)
                return o
            committed = sum(x.remaining for x in self.om.active() if x.side == "sell" and x.token == o.token)
            o.shares = min(o.shares, p.shares - committed)
            if o.shares <= 1e-9:
                o.close("rejected", now, "already_exiting")
                self.om.add(o)
                return o
        return self.om.add(o)

    def cancel(self, order_id: int, now: float) -> None:
        if self.om.cancel(order_id, now):
            self._finalize(self.om.orders[order_id])

    # ---- matching ------------------------------------------------------------
    def process(self, now: float) -> list[Order]:
        touched = []
        for o in self.om.active():
            if now < o.arrive_ts:
                continue
            book = self.books.get(o.token)
            if o.status == "pending":
                o.status = "open"
                if book is None or not book.initialized:
                    o.close("cancelled", now, "no_book")
                else:
                    self._take(o, book, o.arrive_ts)
                    if o.otype == "market" and o.status not in ("filled",):
                        o.close("cancelled", now, "ioc_remainder" if o.filled else "no_liquidity_within_limit")
                touched.append(o)
            elif o.otype == "limit" and book is not None:
                self._rest(o, book, now)
                touched.append(o)
            if o.status not in ("filled", "cancelled", "expired", "rejected") and o.expire_ts and now >= o.expire_ts:
                o.close("expired", now)
            if o.status in ("filled", "cancelled", "expired", "rejected"):
                self._finalize(o)
        self.om.archive_done()
        return touched

    def _take(self, o: Order, book: OutcomeBook, ts: float) -> None:
        levels = book.levels("ask" if o.side == "buy" else "bid")
        for p, s in levels:
            if o.remaining <= 1e-9:
                break
            if (o.side == "buy" and p > o.limit_price + 1e-12) or (o.side == "sell" and p < o.limit_price - 1e-12):
                break
            q = min(s, o.remaining)
            if self.taker_slippage:     # stress: assume worse prices than the displayed book
                p = min(0.999, p + self.taker_slippage) if o.side == "buy" else max(0.001, p - self.taker_slippage)
            self._fill(o, ts, q, p, self.fee_fn(o.meta.get("duration", "15m"), p, q), "taker")

    def _rest(self, o: Order, book: OutcomeBook, now: float) -> None:
        if o.side == "buy":
            crossing = [(p, s) for p, s in book.levels("ask") if p < o.limit_price - 1e-12]
        else:
            crossing = [(p, s) for p, s in book.levels("bid") if p > o.limit_price + 1e-12]
        avail = sum(s for _, s in crossing)
        if avail > 0:
            self._fill(o, now, min(avail, o.remaining), o.limit_price, 0.0, "maker")

    def _fill(self, o: Order, ts: float, q: float, price: float, fee: float, liq: str) -> None:
        o.add_fill(ts, q, price, fee, liq)
        acct = self.account
        if o.side == "buy":
            tmpl = self.pending_pos.get(o.id)
            if tmpl is None:
                return
            reserved_part = min(o.meta.get("reserved", 0), o.meta.get("reserved_per_share", 0) * q)
            acct.reserved -= reserved_part
            o.meta["reserved"] = o.meta.get("reserved", 0) - reserved_part
            acct.apply_buy(tmpl, q, price, fee, ts)
        else:
            tr = acct.apply_sell(o.token, q, price, fee, ts, o.reason, {"order_id": o.id, "liquidity": liq})
            if tr and self.on_trade:
                self.on_trade(tr)
        slip = (price - o.decision_price) * q if o.side == "buy" else (o.decision_price - price) * q
        if o.decision_price:
            acct.slippage_cost += slip
        self.fill_log.append({"ts": ts, "order_id": o.id, "strategy": o.strategy, "slug": o.slug, "outcome": o.outcome,
                              "side": o.side, "shares": q, "price": price, "fee": fee, "liquidity": liq,
                              "slippage": slip, "latency_s": ts - o.created_ts})
        del self.fill_log[:-5000]

    def _finalize(self, o: Order) -> None:
        if o.side == "buy" and o.meta.get("reserved", 0) > 0:
            self.account.reserved = max(0.0, self.account.reserved - o.meta["reserved"])
            o.meta["reserved"] = 0.0
        self.pending_pos.pop(o.id, None)

    # ---- settlement ------------------------------------------------------------------
    def settle(self, token: str, payout: float, now: float, reason: str) -> dict | None:
        """Official resolution: shares redeem at 1 or 0 (no trading fee)."""
        p = self.account.positions.get(token)
        if p is None:
            return None
        tr = self.account.apply_sell(token, p.shares, payout, 0.0, now, reason, {"liquidity": "settlement"})
        if tr and self.on_trade:
            self.on_trade(tr)
        return tr

    def open_orders(self) -> list[dict]:
        return [o.to_dict() for o in self.om.active()]
