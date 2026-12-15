import pytest

from btcpm.events import BookEvent
from btcpm.execution.order_manager import Order
from btcpm.execution.paper_broker import PaperBroker, taker_fee
from btcpm.execution.position_manager import Account, Position
from btcpm.polymarket.orderbook import OutcomeBook
from btcpm.storage.state_manager import StateManager


def mk(bids=((0.48, 100),), asks=((0.52, 100), (0.53, 100), (0.60, 1000))):
    b = OutcomeBook("T")
    b.apply(BookEvent("T", "snapshot", 0.0, None, list(bids), list(asks)))
    return {"T": b}


def broker(books, cash=1000.0, latency=0.3):
    return PaperBroker(Account("s", cash), books, lambda d, p, q: taker_fee(q, p, 0.05), latency, 5)


def buy(br, shares, limit, now=0.0, otype="market", expire=None):
    o = Order("s", "m", "T", "Up", "buy", otype, shares, limit, now, now, expire, decision_price=0.52, meta={"duration": "15m"})
    tmpl = Position("s", "m", "T", "Up", "15m", 900, 0, 0, now)
    return br.submit(o, now, tmpl)


def test_fee_formula():
    assert taker_fee(100, 0.5, 0.05) == pytest.approx(1.25)
    assert taker_fee(100, 0.9, 0.05) == pytest.approx(0.45)
    assert taker_fee(100, 0.5, 0.25, 2) == pytest.approx(100 * 0.25 * 0.0625)


def test_market_order_walks_book_with_partial_fill_and_latency():
    books = mk()
    br = broker(books)
    o = buy(br, 250, 0.53)
    br.process(0.1)
    assert o.status == "pending"                     # not arrived yet (300 ms latency)
    br.process(0.31)
    assert o.filled == 200 and o.status == "cancelled" and o.reject_reason == "ioc_remainder"
    assert o.avg_price == pytest.approx(0.525)
    acct = br.account
    pos = acct.positions["T"]
    assert pos.shares == 200
    fees = taker_fee(100, 0.52, 0.05) + taker_fee(100, 0.53, 0.05)
    assert acct.cash == pytest.approx(1000 - 200 * 0.525 - fees)
    assert acct.reserved == pytest.approx(0.0)


def test_price_moves_during_latency():
    books = mk()
    br = broker(books)
    o = buy(br, 50, 0.53)
    books["T"].apply(BookEvent("T", "snapshot", 0.2, None, [(0.6, 10)], [(0.65, 100)]))   # repriced before arrival
    br.process(0.4)
    assert o.filled == 0 and o.reject_reason == "no_liquidity_within_limit"
    assert br.account.cash == 1000 and br.account.reserved == pytest.approx(0)


def test_rejections():
    br = broker(mk(), cash=10)
    assert buy(br, 3, 0.53).reject_reason.startswith("below_min_size")
    assert buy(br, 100, 0.53).reject_reason == "insufficient_cash"
    s = Order("s", "m", "T", "Up", "sell", "market", 10, 0.4, 0, 0)
    assert br.submit(s, 0).reject_reason == "no_position"


def test_limit_order_rests_fills_through_and_expires():
    books = mk(asks=((0.55, 100),))
    br = broker(books, latency=0.0)
    o = buy(br, 20, 0.50, otype="limit", expire=10)
    br.process(0.0)
    assert o.status == "open" and o.filled == 0
    books["T"].apply(BookEvent("T", "snapshot", 1.0, None, [(0.45, 100)], [(0.49, 8)]))   # trades through our 0.50
    br.process(1.0)
    assert o.filled == 8 and o.fills[0][2] == 0.50 and o.fills[0][4] == "maker" and o.fees == 0
    br.process(11.0)
    assert o.status == "expired"
    assert br.account.reserved == pytest.approx(0)


def test_sell_and_settlement_pnl():
    books = mk()
    br = broker(books, latency=0)
    buy(br, 100, 0.52)
    br.process(0)
    trades = []
    br.on_trade = trades.append
    s = Order("s", "m", "T", "Up", "sell", "market", 40, 0.4, 1, 1, reason="repriced", decision_price=0.48)
    br.submit(s, 1)
    br.process(1)
    assert trades[0]["exit_reason"] == "repriced" and trades[0]["shares"] == 40
    exp = 40 * (0.48 - 0.52) - taker_fee(40, 0.48, 0.05) - taker_fee(100, 0.52, 0.05) * 0.4
    assert trades[0]["pnl"] == pytest.approx(exp)
    br.settle("T", 1.0, 900, "official_resolution")
    assert trades[1]["exit_price"] == 1.0 and "T" not in br.account.positions
    assert br.account.realized_pnl == pytest.approx(sum(t["pnl"] for t in trades))


def test_state_persistence_roundtrip(tmp_path):
    br = broker(mk(), latency=0)
    buy(br, 100, 0.52)
    br.process(0)
    br.account.mark_equity(0, force=True)
    sm = StateManager(tmp_path)
    sm.save_strategy("s", {"account": br.account.to_dict()})
    a2 = Account.from_dict(StateManager(tmp_path).load_strategy("s")["account"])
    assert a2.cash == br.account.cash and a2.positions["T"].shares == 100 and a2.equity_curve
    sm.set_control(stop_requested=True)
    assert sm.control()["stop_requested"]


def test_stress_taker_slippage_worsens_every_taker_fill():
    books = mk()
    br = PaperBroker(Account("s", 1000.0), books, lambda d, p, q: taker_fee(q, p, 0.05), 0.3, 5, taker_slippage=0.01)
    o = buy(br, 100, 0.53)
    br.process(0.31)
    assert o.filled == 100 and o.avg_price == pytest.approx(0.53)          # 0.52 ask + 0.01 penalty
