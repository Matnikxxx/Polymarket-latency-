import dataclasses

from btcpm.config import load_settings
from btcpm.events import BookEvent, MarketEvent
from btcpm.research.hold_study import observe, pick_bets, summarize
from tests.fixtures.synthetic import make_market, scenario

T0 = 1_800_000_000.0


def _events(extra=()):
    m = make_market(T0, "5m")
    done = dataclasses.replace(m, outcome="Up", closed=True)
    ev = scenario(t0=T0, duration="5m", total_s=299.0) + [MarketEvent(done, T0 + 301)] + list(extra)
    return m, sorted(ev, key=lambda e: e.recv_ts)


def test_observes_every_checkpoint_with_later_fill_and_official_outcome():
    m, ev = _events()
    rows = observe(load_settings(), ev)
    assert [r["tau"] for r in rows] == [240, 180, 120, 60, 30]
    assert all(r["outcome"] == "Up" and r["fill_ts"] > r["end_ts"] - r["tau"] for r in rows)


def test_outcome_and_later_prices_never_change_an_earlier_observation():
    m, ev = _events()
    a = observe(load_settings(), ev)[0]
    b = observe(load_settings(), [e for e in ev if e.recv_ts < T0 + 70])[0]      # tau 240 is T0 + 60
    keys = ("p_up", "up_mid", "up_ask", "down_ask", "up_fill", "up_px", "down_px")
    assert [a[k] for k in keys] == [b[k] for k in keys]


def test_order_does_not_fill_when_the_ask_moved_away_during_the_delay():
    m = make_market(T0, "5m")
    gone = BookEvent(m.up_token, "snapshot", T0 + 60.1, T0 + 60.1, [(0.60, 100)], [(0.62, 100)])
    _, ev = _events([gone])
    assert observe(load_settings(), ev)[0]["up_fill"] == 0


def _row(slug, tau, p_up, ask, outcome, low=None, fill=25.0):
    return {"slug": slug, "duration": "5m", "tau": tau, "end_ts": T0 + 300, "fill_ts": T0 + 300 - tau, "p_up": p_up, "up_mid": ask - .01,
            "lag": 0.0, "outcome": outcome, "up_ask": ask, "up_ask_fee": 0.01, "up_fill": fill, "up_px": ask, "up_fee": 0.01,
            "up_low_trade": low, "down_ask": 0.99, "down_ask_fee": 0.0, "down_fill": 25.0, "down_px": 0.99, "down_fee": 0.0,
            "down_low_trade": None}


def test_bets_once_per_market_and_pays_settlement_value():
    rows = [_row("a", 240, 0.70, 0.60, "Up", low=0.60), _row("a", 60, 0.90, 0.60, "Up"),
            _row("b", 240, 0.70, 0.60, "Down", low=0.61), _row("c", 240, 0.62, 0.60, "Up"),
            _row("d", 240, 0.70, 0.60, "Up", fill=0.0), _row("d", 60, 0.70, 0.60, "Up")]
    bets = pick_bets(rows)
    assert [(b["slug"], b["tau"], b["confirmed"]) for b in bets] == [("a", 240, True), ("b", 240, False)]
    assert abs(bets[0]["pnl"] - 25 * (1 - 0.61)) < 1e-9 and abs(bets[1]["pnl"] + 25 * 0.61) < 1e-9
    s = summarize(rows)
    assert abs(s["realistic"] - bets[0]["pnl"]) < 1e-9 and abs(s["worst"] - (s["best"] - 0.5)) < 1e-9
