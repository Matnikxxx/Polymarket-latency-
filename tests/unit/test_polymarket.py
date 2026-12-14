from datetime import datetime
from zoneinfo import ZoneInfo

from btcpm.chainlink.reference_feed import RTDSFeed
from btcpm.events import BookEvent
from btcpm.polymarket.market_data import MarketChannelFeed
from btcpm.polymarket.market_discovery import (candidate_windows, parse_gamma_market, parse_rules, slug_for,
                                               window_start)
from btcpm.polymarket.orderbook import OutcomeBook
from tests.fixtures import messages as M

ET = ZoneInfo("America/New_York")


def test_slugs():
    t = 1_800_000_123.0
    assert window_start(t, "5m") == 1_800_000_000.0
    assert slug_for("15m", window_start(t, "15m")) == f"btc-updown-15m-{int(t // 900 * 900)}"
    s = datetime(2026, 12, 13, 15, 0, tzinfo=ET).timestamp()
    assert slug_for("1h", s) == "bitcoin-up-or-down-december-13-3pm-et"
    assert slug_for("1h", datetime(2026, 7, 4, 0, 0, tzinfo=ET).timestamp()) == "bitcoin-up-or-down-july-4-12am-et"
    w = candidate_windows(t, "5m", 1)
    assert len(w) == 2 and w[1][1] == w[0][2]


def test_rules_parsing():
    assert parse_rules("resolves using the Chainlink BTC/USD data stream") == ("chainlink", 0.0)
    assert parse_rules("Chainlink ... a 60-second TWAP of the price") == ("chainlink", 60.0)
    assert parse_rules("uses time-weighted average over 30 seconds", "chainlink")[1] == 30.0
    assert parse_rules("Binance 1 hour candle BTC/USDT close")[0] == "binance"


def test_gamma_parse_and_outcome():
    ev = M.gamma_event("btc-updown-15m-1", ptb=100123.4)[0]
    m = parse_gamma_market(ev["markets"][0], ev, "15m", 0, 900, "btc-updown-15m-1")
    assert (m.up_token, m.down_token, m.resolution_source) == ("UPTOKEN", "DNTOKEN", "chainlink")
    assert m.price_to_beat == 100123.4 and m.price_to_beat_type == "official" and m.found
    ev = M.gamma_event("s", closed=True, prices=("0", "1"))[0]
    assert parse_gamma_market(ev["markets"][0], ev, "15m", 0, 900, "s").outcome == "Down"


def test_market_channel_parse_and_book():
    f = MarketChannelFeed("wss://x", lambda e: None)
    assert f.parse("PONG", 1.0) == []
    snap = f.parse(M.pm_book("A"), 1.0)[0]
    b = OutcomeBook("A")
    b.apply(snap)
    assert (b.best_bid(), b.best_ask(), round(b.spread(), 2)) == (0.48, 0.52, 0.04)
    d = f.parse(M.pm_price_change("A", "0.51", "80", "SELL"), 2.0)[0]
    assert b.apply(d) and b.best_ask() == 0.51
    legacy = '{"event_type":"price_change","asset_id":"A","timestamp":"1","changes":[{"price":"0.51","side":"SELL","size":"0"}]}'
    b.apply(f.parse(legacy, 3.0)[0])
    assert b.best_ask() == 0.52
    filled, avg = b.sweep("buy", 200)
    assert filled == 200 and abs(avg - (150 * 0.52 + 50 * 0.53) / 200) < 1e-12
    assert b.sweep("buy", 200, limit=0.52) == (150, 0.52)
    assert b.depth_usd("buy", 0.0) == 0.52 * 150


def test_rtds_parse():
    f = RTDSFeed("wss://x", lambda e: None)
    sub = f.subscribe_messages()[0]["subscriptions"]
    assert sub[0]["topic"] == "crypto_prices_chainlink" and '"btc/usd"' in sub[0]["filters"]
    r = f.parse(M.rtds_chainlink(100000.5), 5.0)[0]
    assert (r.source, r.value, r.ref_ts, r.data_type) == ("chainlink", 100000.5, M.T_MS / 1000, "official")
    assert f.parse(M.rtds_chainlink(100000.5), 5.0) == []     # dup
    assert f.parse("pong", 1.0) == []


def test_price_fields_diagnostic_collects_named_price_scalars():
    from btcpm.polymarket.market_discovery import price_fields
    ev = {"eventMetadata": {"priceToBeat": 100000.5, "finalPrice": 100010.0}, "title": "x",
          "markets": [{"bestBid": 0.4, "lastTradePrice": 0.41, "outcomePrices": "[\"0\",\"1\"]"}]}
    f = price_fields({"event": ev, "market": ev["markets"][0]})
    assert f == {"event.eventMetadata.priceToBeat": 100000.5, "event.eventMetadata.finalPrice": 100010.0,
                 "market.lastTradePrice": 0.41}
