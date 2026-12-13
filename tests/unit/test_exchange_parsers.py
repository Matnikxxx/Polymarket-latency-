import json

from btcpm.exchanges.binance import BinanceFeed, parse_aggtrades_zip
from btcpm.exchanges.bybit import BybitFeed
from btcpm.exchanges.coinbase import CoinbaseFeed
from btcpm.exchanges.kraken import KrakenFeed
from btcpm.exchanges.okx import OkxFeed
from btcpm.feeds.timestamp_manager import parse_iso
from tests.fixtures import messages as M

noop = lambda e: None


def test_binance_trade_bbo_dedup_and_gaps():
    f = BinanceFeed(["wss://x/stream"], noop)
    assert f.urls[0].endswith("?streams=btcusdt@trade/btcusdt@bookTicker")
    t = f.parse(M.binance_trade(1, maker=True), 1.0)[0]
    assert (t.kind, t.side, t.price, t.exch_ts) == ("trade", "sell", 100000.10, M.T_MS / 1000)
    assert f.parse(M.binance_trade(1), 1.0) == []           # duplicate
    assert f.status.duplicates == 1
    f.parse(M.binance_trade(3), 1.0)                         # skipped id 2 -> gap
    assert f.status.seq_gaps == 1
    b = f.parse(M.binance_bbo(), 2.0)[0]
    assert b.kind == "bbo" and b.exch_ts is None and b.bid == 100000.0 and b.ask == 100000.2


def test_coinbase_book_trades_aggressor_and_seq():
    f = CoinbaseFeed(["wss://x"], noop)
    assert [m["channel"] for m in f.subscribe_messages()] == ["level2", "market_trades", "heartbeats"]
    ev = f.parse(M.coinbase_l2(0, "snapshot"), 1.0)
    assert ev[0].bid == 100000.0 and ev[0].ask == 100000.5
    assert abs(ev[0].exch_ts - parse_iso("2027-01-15T08:00:00.123456Z")) < 1e-6
    tr = f.parse(M.coinbase_trade(1, px="100000.50", side="SELL"), 1.1)[0]
    assert tr.side == "buy"                                   # traded at the ask -> buyer aggressed
    f.parse(M.coinbase_trade(5, tid="2"), 1.2)
    assert f.status.seq_gaps == 1
    # removing best bid level updates BBO
    upd = [{"side": "bid", "event_time": "2027-01-15T08:00:01Z", "price_level": "99999.00", "new_quantity": "1"},
           {"side": "bid", "event_time": "2027-01-15T08:00:01Z", "price_level": "100000.00", "new_quantity": "0"}]
    ev = f.parse(M.coinbase_l2(6, "update", upd), 1.3)
    assert ev[0].bid == 99999.0


def test_okx_bybit_kraken():
    o = OkxFeed(["wss://x"], noop)
    assert o.parse("pong", 1.0) == []
    assert o.parse(M.okx_trade(), 1.0)[0].side == "buy"
    assert o.parse(M.okx_bbo(100), 1.0)[0].bid == 100000.9
    assert o.parse(M.okx_bbo(99), 1.0) == []                 # stale seq rejected
    b = BybitFeed(["wss://x"], noop)
    assert b.parse(M.bybit_trade(), 1.0)[0].side == "sell"
    ob = b.parse(M.bybit_ob(), 1.0)[0]
    assert (ob.bid, ob.ask, ob.exch_ts) == (100001.9, 100002.1, (M.T_MS - 3) / 1000)
    k = KrakenFeed(["wss://x"], noop)
    kt = k.parse(M.kraken_trade(), 1.0)[0]
    assert kt.side == "buy" and kt.seq == 7
    tk = k.parse(M.kraken_ticker(), 1.0)[0]
    assert tk.exch_ts is None and tk.bid == 100002.9           # no timestamp -> never invented
    assert k.parse(json.dumps({"channel": "heartbeat"}), 1.0) == []


def test_parse_errors_are_counted_not_raised():
    import asyncio
    f = BinanceFeed(["wss://x/stream"], noop)
    asyncio.run(f.handle_raw("{not json", 1.0))
    assert f.status.parse_errors == 1


def test_binance_aggtrades_zip_microseconds():
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "1,100000.0,0.5,1,1,1800000000000000,True,True\n2,100001.0,0.1,2,2,1800000000500000,False,True\n")
    df = parse_aggtrades_zip(buf.getvalue())
    assert list(df.side) == ["sell", "buy"]
    assert df.exch_ts.iloc[1] == 1800000000.5


def test_coinbase_heartbeats_are_not_sequence_gaps():
    import json
    from btcpm.exchanges.coinbase import CoinbaseFeed
    f = CoinbaseFeed(["wss://x"], lambda e: None)
    f.parse(M.coinbase_l2(1, kind="snapshot"), 1.0)
    f.parse(json.dumps({"channel": "heartbeats", "sequence_num": 2, "events": []}), 1.1)
    f.parse(M.coinbase_trade(3, tid="hb"), 1.2)
    assert f.status.seq_gaps == 0
    f.parse(M.coinbase_trade(5, tid="hb2"), 1.3)
    assert f.status.seq_gaps == 1 and f._resubscribe      # gap -> resync requested
