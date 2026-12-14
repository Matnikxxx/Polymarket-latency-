import math

import pytest

from btcpm.chainlink.client import decode_latest_round
from btcpm.chainlink.twap import ReferenceState, step_integral, twap
from btcpm.events import RefTick
from btcpm.polymarket.market_discovery import Market
from btcpm.prediction.probability_model import prob_at_or_above, settlement_moments
from btcpm.prediction.settlement_predictor import SettlementPredictor


def test_step_twap():
    ts, vs = [0, 10, 20], [100.0, 110.0, 90.0]
    assert twap(ts, vs, 0, 20) == 105.0
    assert twap(ts, vs, 5, 15) == 105.0
    total, cov = step_integral(ts, vs, -10, 30)
    assert cov == 40 - 10                      # no backwards extrapolation before first obs
    assert twap([], [], 0, 1) is None


def test_settlement_moments_cases():
    m, s = settlement_moments(100, 2, 100, 0)
    assert (m, s) == (100, 20)
    m, s = settlement_moments(100, 2, 100, 60)          # tau >= W
    assert math.isclose(s, 2 * math.sqrt(100 - 60 + 20))
    m, s = settlement_moments(100, 2, 30, 60, observed_integral=30 * 99)   # tau < W
    assert math.isclose(m, (30 * 99 + 100 * 30) / 60)
    assert math.isclose(s, 2 * math.sqrt(30 ** 3 / 3) / 60)
    assert settlement_moments(100, 1, 0, 0) == (100, 0)


def test_probability_monotone_and_ties():
    ps = [prob_at_or_above(100 + d, 10, 100) for d in (-20, -5, 0, 5, 20)]
    assert ps == sorted(ps) and math.isclose(ps[2], 0.5)
    assert prob_at_or_above(100, 0, 100) == 1.0          # tie resolves Up
    assert prob_at_or_above(100 + 5, 10, 100, df=math.inf) == pytest.approx(0.6915, abs=1e-3)


def test_reference_state_and_predictor():
    r = ReferenceState("chainlink")
    for i, v in enumerate([100000, 100010, 100020]):
        r.add(RefTick("chainlink", v, 1000 + i, 1000.5 + i), composite_at_recv=v + 10)
    assert r.value_at(1001.5) == 100010 and r.value_at(2000) is None
    nc = r.nowcast(100050)
    assert nc < 100050                                  # basis negative (chainlink below composite)
    m = Market("s", "15m", 1000, 1900, "U", "D", resolution_source="chainlink", found=True)
    p = SettlementPredictor().predict(m, 1002.5, r, 100050, 1e-4)
    assert m.price_to_beat == 100000 and m.price_to_beat_type == "reconstructed"
    assert p.reference_type == "estimated" and 0.5 < p.p_up < 1 and math.isclose(p.p_up + p.p_down, 1)
    m2 = Market("s2", "15m", 5000, 5900, "U", "D", resolution_source="chainlink")
    assert SettlementPredictor().predict(m2, 5001, r, 100050, 1e-4) is None   # no threshold data -> no guess


def test_onchain_decode():
    words = [1, 9_876_543_210_000, 0, 1_800_000_000, 1]
    hexdata = "0x" + "".join(f"{w:064x}" for w in words)
    assert decode_latest_round(hexdata) == (98765.4321, 1_800_000_000.0)


def test_basis_anchor_from_price_to_beat_without_chainlink_stream():
    from btcpm.config import load_settings
    from btcpm.engine import Engine
    from btcpm.events import MarketEvent, Tick
    from tests.fixtures.synthetic import make_market
    eng = Engine(load_settings("config"))
    t0 = 1_800_000_000.0
    for k, v in enumerate(("binance", "coinbase", "okx")):
        eng.process(Tick(v, "bbo", t0 - 1 + k * 0.01, None, bid=99_999.5, ask=100_000.5, bid_qty=1, ask_qty=1))
    m = make_market(t0, ptb=100_050.0)                     # official Chainlink at start = composite + 5 bps
    for k, v in enumerate(("binance", "coinbase", "okx")):
        eng.process(Tick(v, "bbo", t0 + 30 + k * 0.01, None, bid=99_999.5, ask=100_000.5, bid_qty=1, ask_qty=1))
    eng.process(MarketEvent(m, t0 + 31))                    # price-to-beat published after start
    assert eng.chainlink.last() is None and eng.chainlink.basis_n == 1
    assert abs(eng.chainlink.nowcast(100_000.0) - 100_050.0) < 1e-6
    assert eng.chainlink_age() == 0.0
    p = eng.predict(eng.markets[m.slug])
    assert p is not None and p.reference_type == "reconstructed" and abs(p.reference_now - 100_050) < 1e-6


def test_previous_final_price_fills_missing_price_to_beat_in_either_order():
    from btcpm.config import load_settings
    from btcpm.engine import Engine
    from btcpm.events import MarketEvent, Tick
    from btcpm.polymarket.market_discovery import Market
    from tests.fixtures.synthetic import make_market
    t0 = 1_800_000_000.0
    T = t0 + 300                                          # boundary: 5m window ends, next ones start

    def no_ptb(start, duration):
        m = make_market(start, duration)
        m.price_to_beat, m.price_to_beat_type = None, "missing"
        return m

    prev = make_market(t0, "5m", ptb=99_000.0)
    prev.final_price = 100_050.0
    for close_first in (True, False):
        eng = Engine(load_settings("config"))
        for k, v in enumerate(("binance", "coinbase", "okx")):
            eng.process(Tick(v, "bbo", T - 1 + k * 0.01, None, bid=99_999.5, ask=100_000.5, bid_qty=1, ask_qty=1))
        nxt5, nxt15 = no_ptb(T, "5m"), no_ptb(T, "15m")
        order = [prev, nxt5, nxt15] if close_first else [nxt5, nxt15, prev]
        for k, m in enumerate(order):
            eng.process(MarketEvent(m, T + 30 + k))
        for m in (nxt5, nxt15):
            x = eng.markets[m.slug]
            assert (x.price_to_beat, x.price_to_beat_type) == (100_050.0, "official"), (close_first, m.duration)
            assert x.extra["price_to_beat_source"] == "previous_final_price"
        assert eng.markets[prev.slug].price_to_beat == 99_000.0   # a window's own open is untouched
        hourly = no_ptb(T, "1h")
        hourly.resolution_source = "binance"
        eng.process(MarketEvent(hourly, T + 40))
        assert eng.markets[hourly.slug].price_to_beat is None    # Binance-resolved: never a Chainlink close
        assert eng.chainlink.basis_n == 1                          # one anchor per boundary
    assert Market.from_dict({**prev.to_dict(), "bogus": 1}).final_price == 100_050.0


def test_missing_open_estimated_from_composite_and_basis_then_replaced_by_official():
    import math
    from btcpm.config import load_settings
    from btcpm.engine import Engine
    from btcpm.events import MarketEvent, Tick
    from tests.fixtures.synthetic import make_market
    eng = Engine(load_settings("config"))
    t0 = 1_800_000_000.0

    def quotes(t, mid):
        for k, v in enumerate(("binance", "coinbase", "okx")):
            eng.process(Tick(v, "bbo", t + k * 0.01, None, bid=mid - 0.5, ask=mid + 0.5, bid_qty=1, ask_qty=1))

    quotes(t0 - 1, 100_000.0)
    eng.process(MarketEvent(make_market(t0 - 300, "5m", ptb=99_950.0), t0 - 0.5))   # an earlier anchor sets the basis
    eng.chainlink.basis, eng.chainlink.basis_n = math.log(1.0005), 1                # +5 bps, deterministic
    nxt = make_market(t0, "5m")
    nxt.price_to_beat, nxt.price_to_beat_type = None, "missing"
    eng.process(MarketEvent(nxt, t0 + 0.5))
    quotes(t0 + 60, 100_020.0)
    p = eng.predict(eng.markets[nxt.slug])
    assert p is not None and p.threshold_type == "reconstructed"
    assert abs(p.threshold - 100_000.0 * 1.0005) < 0.05                          # composite at open x exp(basis)
    sd_est = p.std
    official = make_market(t0, "5m", ptb=p.threshold)
    eng.process(MarketEvent(official, t0 + 61))
    p2 = eng.predict(eng.markets[nxt.slug])
    assert p2.threshold_type == "official" and p2.std < sd_est                   # threshold error removed
