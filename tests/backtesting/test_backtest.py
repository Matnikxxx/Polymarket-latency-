import math

import pandas as pd

from btcpm.backtesting.event_replay import approximate_events, list_sessions, replay_recording
from btcpm.backtesting.performance_metrics import compute, max_drawdown
from btcpm.backtesting.portfolio_simulator import run_backtest
from btcpm.config import load_settings
from btcpm.events import BookEvent, MarketEvent, RefTick, Tick
from btcpm.research.experiment_manager import ExperimentRegistry
from btcpm.research.parameter_optimizer import optimize, sample_space, split_by_time, verdict
from btcpm.storage.parquet_store import EventRecorder
from tests.fixtures.synthetic import make_market, scenario

S = load_settings("config")


def test_recording_roundtrip_and_ordering(tmp_path):
    rec = EventRecorder(tmp_path, "s1", flush_every=50)
    evs = scenario(total_s=30)
    for e in evs:
        rec.add(e)
    meta = rec.close()
    assert sum(meta["counts"].values()) == len(evs)
    out = list(replay_recording(list_sessions(tmp_path)))
    assert len(out) == len(evs)
    ts = [e.recv_ts for e in out]
    assert ts == sorted(ts)
    assert {type(e) for e in out} == {Tick, RefTick, BookEvent, MarketEvent}
    # tie-break: at equal time markets < ticks < refs < books
    a = run_backtest(S, evs, "x", benchmark=False)
    b = run_backtest(S, out, "x", benchmark=False)
    assert a["strategies"]["pure_latency"]["metrics"]["net_profit"] == b["strategies"]["pure_latency"]["metrics"]["net_profit"]


def test_deterministic():
    r1 = run_backtest(S, scenario(seed=3), "x")
    r2 = run_backtest(S, scenario(seed=3), "x")
    for n in r1["strategies"]:
        assert r1["strategies"][n]["metrics"].get("net_profit") == r2["strategies"][n]["metrics"].get("net_profit")


def test_approximate_events_are_labelled_and_ordered():
    m = make_market(1000.0)
    m.outcome = "Up"
    trades = pd.DataFrame({"exch_ts": [1001.0, 1002.5, 1003.0], "price": [1.0, 2.0, 3.0], "qty": [1, 1, 1],
                           "side": ["buy", "sell", "buy"], "source": "binance"})
    prices = pd.DataFrame({"t": [1001.0, 1060.0], "token": [m.up_token, m.up_token], "p": [0.5, 0.6]})
    ev = list(approximate_events(trades, prices, [m], 0.01, 50))
    assert [e.recv_ts for e in ev] == sorted(e.recv_ts for e in ev)
    refs = [e for e in ev if isinstance(e, RefTick)]
    assert refs and all(r.data_type == "estimated" for r in refs)
    mevs = [e for e in ev if isinstance(e, MarketEvent)]
    assert mevs[0].market.outcome is None and mevs[-1].market.outcome == "Up"   # outcome only after end (no look-ahead)
    assert mevs[-1].recv_ts > m.end_ts


def test_metrics():
    tr = [{"pnl": p, "hold_s": 10, "return_pct": p, "fees": 0.1, "shares": 10, "entry_price": 0.5} for p in (2, -1, 3, -1, -1)]
    curve = [(0, 100), (1, 102), (2, 101), (3, 104), (4, 102), (5, 101)]
    m = compute(tr, curve, 100)
    assert m["total_trades"] == 5 and m["win_rate"] == 0.4 and m["profit_factor"] == 5 / 3
    assert m["max_consecutive_losses"] == 2
    assert math.isclose(max_drawdown(curve)[0], 3)


def test_walk_forward_no_overlap(tmp_path):
    evs = []
    for i in range(3):
        evs += scenario(t0=1_800_000_000 + i * 900, seed=i, total_s=300)
    evs.sort(key=lambda e: e.recv_ts)
    folds = split_by_time(evs, [1 / 3] * 3)
    assert sum(map(len, folds)) == len(evs)
    assert max(e.recv_ts for e in folds[0]) < min(e.recv_ts for e in folds[1])
    reg = ExperimentRegistry(tmp_path)
    res = optimize(S, folds, "pure_latency", {"move_threshold_bps": [6.0, 50.0]}, min_trades=1, registry=reg, study="t")
    assert res["grid_size"] == 2 and len(res["walk_forward"]) == 2
    assert not reg.load().empty
    assert res["oos"]["verdict"].startswith("INSUFFICIENT_DATA")
    assert len(sample_space({"a": [1, 2, 3], "b": [1, 2]}, 4)) == 4


def test_verdicts():
    assert verdict({"folds_evaluated": 3, "oos_trades": 50, "oos_net_profit": -1, "oos_positive_folds": 1}).startswith("NOT_PROFITABLE")
    assert verdict({"folds_evaluated": 3, "oos_trades": 50, "oos_net_profit": 5, "oos_positive_folds": 1}).startswith("INCONCLUSIVE")


def test_stress_command_runs_grid_on_recorded_sessions(tmp_path):
    import json
    from btcpm.cli import main
    from btcpm.config import load_settings
    from btcpm.storage.parquet_store import EventRecorder
    from tests.fixtures.synthetic import scenario
    rec = EventRecorder(tmp_path / "recordings", "s1")
    for ev in scenario():
        rec.add(ev)
    rec.close()
    import os
    os.environ["BTCPM_DATA_DIR"] = str(tmp_path)
    try:
        assert load_settings("config").data_path == tmp_path
        main(["stress", "--last", "1", "--latencies", "300,3000", "--slippages", "0,0.05"])
    finally:
        del os.environ["BTCPM_DATA_DIR"]
    out = json.loads((tmp_path / "research" / "stress_test.json").read_text())
    assert out["sessions"] == ["s1"] and len(out["grid"]) == 4
    base, worst = out["grid"][0]["strategies"]["pure_latency"], out["grid"][-1]["strategies"]["pure_latency"]
    assert base["total_trades"] > 0 and worst["net_profit"] < base["net_profit"]
