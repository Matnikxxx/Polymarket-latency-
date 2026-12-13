"""Sample wire messages in each venue's documented format (for deterministic parser tests
and mock servers). Values are illustrative test inputs, not market data."""
import json

T_MS = 1_800_000_000_000


def binance_trade(tid=1, px="100000.10", qty="0.01", maker=False, t=T_MS):
    return json.dumps({"stream": "btcusdt@trade", "data": {"e": "trade", "E": t + 2, "s": "BTCUSDT", "t": tid, "p": px,
                                                           "q": qty, "T": t, "m": maker, "M": True}})


def binance_bbo(u=10, b="100000.00", a="100000.20"):
    return json.dumps({"stream": "btcusdt@bookTicker", "data": {"u": u, "s": "BTCUSDT", "b": b, "B": "1.5", "a": a, "A": "2.0"}})


def coinbase_l2(seq, kind="update", updates=None, ts="2027-01-15T08:00:00.123456789Z"):
    updates = updates or [{"side": "bid", "event_time": ts, "price_level": "100000.00", "new_quantity": "1.0"},
                          {"side": "offer", "event_time": ts, "price_level": "100000.50", "new_quantity": "2.0"}]
    return json.dumps({"channel": "l2_data", "client_id": "", "timestamp": ts, "sequence_num": seq,
                       "events": [{"type": kind, "product_id": "BTC-USD", "updates": updates}]})


def coinbase_trade(seq, tid="1", px="100000.50", side="SELL", ts="2027-01-15T08:00:00.2Z"):
    return json.dumps({"channel": "market_trades", "client_id": "", "timestamp": ts, "sequence_num": seq,
                       "events": [{"type": "update", "trades": [{"trade_id": tid, "product_id": "BTC-USD", "price": px,
                                                                 "size": "0.02", "side": side, "time": ts}]}]})


def okx_trade(tid="5", px="100001.0", t=T_MS):
    return json.dumps({"arg": {"channel": "trades", "instId": "BTC-USDT"},
                       "data": [{"instId": "BTC-USDT", "tradeId": tid, "px": px, "sz": "0.1", "side": "buy", "ts": str(t), "count": "1"}]})


def okx_bbo(seq=100, t=T_MS):
    return json.dumps({"arg": {"channel": "bbo-tbt", "instId": "BTC-USDT"},
                       "data": [{"asks": [["100001.1", "0.5", "0", "2"]], "bids": [["100000.9", "0.7", "0", "3"]], "ts": str(t), "seqId": seq}]})


def bybit_trade(i="t1", px="100002.0", t=T_MS):
    return json.dumps({"topic": "publicTrade.BTCUSDT", "type": "snapshot", "ts": t,
                       "data": [{"i": i, "T": t, "p": px, "v": "0.05", "S": "Sell", "s": "BTCUSDT", "BT": False}]})


def bybit_ob(u=1000, t=T_MS):
    return json.dumps({"topic": "orderbook.1.BTCUSDT", "type": "snapshot", "ts": t, "cts": t - 3,
                       "data": {"s": "BTCUSDT", "b": [["100001.9", "0.3"]], "a": [["100002.1", "0.4"]], "u": u, "seq": 5}})


def kraken_trade(tid=7, px=100003.0, ts="2027-01-15T08:00:00.500000Z"):
    return json.dumps({"channel": "trade", "type": "update", "data": [{"symbol": "BTC/USD", "side": "buy", "price": px,
                                                                       "qty": 0.01, "ord_type": "market", "trade_id": tid, "timestamp": ts}]})


def kraken_ticker(bid=100002.9, ask=100003.1):
    return json.dumps({"channel": "ticker", "type": "update", "data": [{"symbol": "BTC/USD", "bid": bid, "bid_qty": 1.2,
                                                                        "ask": ask, "ask_qty": 0.8, "last": 100003.0, "volume": 1000.0}]})


def pm_book(asset, bids=(("0.48", "100"), ("0.47", "200")), asks=(("0.52", "150"), ("0.53", "300")), t=T_MS):
    return json.dumps([{"event_type": "book", "asset_id": asset, "market": "0xabc", "timestamp": str(t), "hash": "h",
                        "bids": [{"price": p, "size": s} for p, s in bids], "asks": [{"price": p, "size": s} for p, s in asks]}])


def pm_price_change(asset, price="0.51", size="80", side="SELL", t=T_MS):
    return json.dumps({"event_type": "price_change", "market": "0xabc", "timestamp": str(t),
                       "price_changes": [{"asset_id": asset, "price": price, "size": size, "side": side, "hash": "h2",
                                          "best_bid": "0.48", "best_ask": price}]})


def rtds_chainlink(value=100000.5, t=T_MS):
    return json.dumps({"topic": "crypto_prices_chainlink", "type": "update", "timestamp": t + 50,
                       "payload": {"symbol": "btc/usd", "timestamp": t, "value": value}})


def gamma_event(slug, up="UPTOKEN", down="DNTOKEN", closed=False, prices=("0.5", "0.5"), ptb=None,
                desc="This market will resolve to \"Up\" if the Chainlink BTC/USD data stream price at the end is greater than or equal to the price at the beginning."):
    mk = {"id": "1", "question": "Bitcoin Up or Down", "conditionId": "0xcond", "slug": slug, "description": desc,
          "outcomes": json.dumps(["Up", "Down"]), "clobTokenIds": json.dumps([up, down]), "outcomePrices": json.dumps(list(prices)),
          "active": not closed, "closed": closed, "acceptingOrders": not closed, "volume": "1234.5", "liquidity": "5000",
          "bestBid": 0.49, "bestAsk": 0.51, "orderPriceMinTickSize": 0.01, "orderMinSize": 5}
    ev = {"slug": slug, "markets": [mk]}
    if ptb is not None:
        ev["eventMetadata"] = {"priceToBeat": ptb}
    return [ev]
