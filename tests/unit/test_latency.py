import numpy as np

from btcpm.events import Tick
from btcpm.feeds.feed_normalizer import ExchangeState
from btcpm.feeds.timestamp_manager import ClockMonitor, parse_iso
from btcpm.latency.latency_monitor import LatencyMonitor
from btcpm.latency.latency_statistics import summarize
from btcpm.latency.price_discovery import lead_lag_matrix


def test_parse_iso_nanos():
    assert parse_iso("2027-01-15T08:00:00.123456789Z") == parse_iso("2027-01-15T08:00:00.123456Z")
    assert parse_iso("2027-01-15T08:00:00Z") % 1 == 0


def test_summary_percentiles():
    s = summarize([i / 1000 for i in range(1, 101)])
    assert s["n"] == 100 and abs(s["median"] - 50.5) < 1e-9 and s["max"] == 100 and s["p99"] > s["p95"] > s["p75"]
    assert summarize([]) == {"n": 0}


def test_clock_monitor():
    c = ClockMonitor()
    for i in range(10):
        c.observe("x", 100.0 + i, 100.05 + i)
    c.record_probe("x", 1000.0, 1000.1, 1000.3)
    s = c.summary()["x"]
    assert abs(s["median_ms"] - 50) < 1e-6 and abs(s["local_skew_ms"] - 200) < 1e-6


def test_move_detection_and_reactions():
    lm = LatencyMonitor(lookback_s=1.0, threshold_bps=5, confirm_bps=3, horizon_s=5)
    a, b = ExchangeState("a"), ExchangeState("b")
    for t in np.arange(0, 2, 0.1):
        for st in (a, b):
            st.on_tick(Tick(st.source, "bbo", t, t, bid=100, ask=100))
    a.on_tick(Tick("a", "bbo", 2.0, 2.0, bid=100.1, ask=100.1))     # +10bps
    lm.on_exchange("a", a, 2.0, 2.0)
    assert len(lm.open) == 1 and lm.open[0].leader == "a"
    b.on_tick(Tick("b", "bbo", 2.3, 2.25, bid=100.1, ask=100.1))
    lm.on_exchange("b", b, 2.3, 2.25)
    mv = lm.open[0]
    assert abs(mv.reactions["b"]["recv_lag"] - 0.3) < 1e-9 and abs(mv.reactions["b"]["exch_lag"] - 0.25) < 1e-9
    lm.on_chainlink(100.2, 2.6, 2.8, 100.0)
    assert abs(mv.chainlink["same_dir_recv_lag"] - 0.8) < 1e-9
    lm.tick(10.0)
    assert lm.done and lm.report()["leader_counts"]["a"] == 1


def test_lead_lag_recovers_known_lag():
    rng = np.random.default_rng(0)
    t = np.arange(0, 600, 0.05)
    p = 100 * np.exp(np.cumsum(rng.normal(0, 1e-4, t.size)))
    lag = 0.2
    res = lead_lag_matrix({"lead": (t, p), "lag": (t + lag, p)}, step_s=0.05, max_lag_s=1.0)
    pair = res["pairs"][0]
    lead_ms = pair["lead_ms_a_over_b"] if pair["a"] == "lead" else -pair["lead_ms_a_over_b"]
    assert abs(lead_ms - 200) < 1e-6
