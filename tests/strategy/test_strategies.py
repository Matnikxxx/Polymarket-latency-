from btcpm.backtesting.portfolio_simulator import run_backtest
from btcpm.config import load_settings
from btcpm.engine import Engine
from btcpm.strategies import LatencyMomentumStrategy, PureLatencyStrategy
from btcpm.strategies.signal_engine import detect_move
from tests.fixtures.synthetic import scenario

S = load_settings("config")


def run(events, **kw):
    return run_backtest(S, events, "synthetic", benchmark=False, **kw)["strategies"]


def test_both_strategies_trade_lagging_reprice_up_and_down():
    for jump, outcome in ((15, "Up"), (-15, "Down")):
        r = run(scenario(jump_bps=jump))
        for n in ("pure_latency", "latency_momentum"):
            tr = r[n]["trades"]
            assert tr, n
            assert tr[0]["outcome"] == outcome
            assert tr[0]["entry_price"] < 0.6 and tr[0]["pnl"] > 0


def test_no_trade_when_polymarket_already_repriced():
    r = run(scenario(pm_lag_s=0.0, pm_reprice_to=0.97))   # fully repriced at the jump
    assert all(not r[n]["trades"] for n in ("pure_latency", "latency_momentum"))
    assert any(k.startswith("risk:edge_below_min") or k in ("too_far_from_expiry", "price_above_max", "edge_below_costs_margin")
               for k in r["pure_latency"]["metrics"]["signals_by_outcome"])


def test_no_trade_when_market_never_reprices_beyond_costs_is_honest():
    # Polymarket stays at 0.5 and BTC reverts: any entry must exit without assuming convergence
    r = run(scenario(revert=True, pm_reprice_to=0.5))
    for n in ("pure_latency", "latency_momentum"):
        for t in r[n]["trades"]:
            assert t["exit_reason"] != "repriced" or t["pnl"] <= 0.05 * t["shares"]


def test_unconfirmed_move_rejected():
    eng = Engine(S)
    p = S.strategies["pure_latency"].model_copy(update={"min_confirmations": 5})
    for ev in scenario(jump_t=20, total_s=20.3, lag_s=5.0):
        eng.process(ev)
    mv, why = detect_move(eng, p)
    assert mv is None and why == "unconfirmed"


def test_signals_logged_with_reasons_and_independent_accounts():
    res = run_backtest(S, scenario(), "synthetic", benchmark=True)
    pl, lm = res["strategies"]["pure_latency"], res["strategies"]["latency_momentum"]
    assert pl["metrics"]["starting_balance"] == lm["metrics"]["starting_balance"] == 500
    assert any(s["outcome"] == "entered" for s in pl["signals"])
    assert "benchmark_buy_up_hold" in res["strategies"]


def test_momentum_filter_blocks_weak_momentum():
    params = {"latency_momentum": {"momentum_min_score": 0.99}}
    r = run_backtest(S, scenario(), "synthetic", ["latency_momentum"], params, benchmark=False)["strategies"]["latency_momentum"]
    assert not r["trades"] and any(k.startswith("filter:") for k in r["metrics"]["signals_by_outcome"])


def test_strategy_classes_exist():
    assert PureLatencyStrategy.name == "pure_latency" and LatencyMomentumStrategy.name == "latency_momentum"


def _blocked(params: dict, reason: str):
    for n in ("pure_latency", "latency_momentum"):
        r = run_backtest(S, scenario(), "synthetic", [n], {n: params}, benchmark=False)["strategies"][n]
        assert not r["trades"] and reason in r["metrics"]["signals_by_outcome"], (n, r["metrics"]["signals_by_outcome"])


def test_entry_price_cap_blocks():
    _blocked({"max_entry_price": 0.3}, "price_above_max")


def test_edge_must_beat_round_trip_costs_by_margin():
    _blocked({"min_net_edge": 0.9}, "edge_below_costs_margin")


def test_late_entry_needs_live_chainlink_stream():
    # synthetic scenario streams Chainlink: late entries allowed while fresh, blocked once "stale"
    r = run_backtest(S, scenario(), "synthetic", ["pure_latency"], {"pure_latency": {"late_entry_s": 1e6}},
                     benchmark=False)["strategies"]["pure_latency"]
    assert r["trades"]
    _blocked({"late_entry_s": 1e6, "live_ref_max_age_s": 1e-6}, "late_without_live_chainlink")


def test_stop_loss_grace_period():
    from types import SimpleNamespace as NS
    st = PureLatencyStrategy(S.strategies["pure_latency"].model_copy(update={"stop_loss": 0.10, "stop_grace_s": 5}))
    st.engine = NS(fresh_venues=lambda: ["a", "b", "c", "d", "e"], markets={})
    st.risk = NS(cfg=NS(min_healthy_exchanges=3), max_hold_s=60)
    pos = NS(slug="x", shares=10, avg_price=0.6, opened_ts=100.0)
    assert st.common_exits(pos, 0.48, 10, 101) is None                     # -0.12 inside grace: noise
    assert st.common_exits(pos, 0.39, 10, 101) == ("stop_loss", 1.0)       # -0.21 >= 2x stop
    assert st.common_exits(pos, 0.48, 10, 106) == ("stop_loss", 1.0)       # after grace: normal stop


def test_entry_blocked_when_book_lags_server():
    # synthetic books carry ts == recv_ts (0 lag): trades happen; any lag above the limit blocks them
    r = run_backtest(S, scenario(), "synthetic", ["pure_latency"], {"pure_latency": {"max_book_lag_s": 1.0}},
                     benchmark=False)["strategies"]["pure_latency"]
    assert r["trades"]
    import dataclasses
    lagged = [dataclasses.replace(e, ts=e.recv_ts - 3.0) if type(e).__name__ == "BookEvent" else e for e in scenario()]
    r2 = run_backtest(S, lagged, "synthetic", ["pure_latency"], benchmark=False)["strategies"]["pure_latency"]
    assert not r2["trades"] and "book_lagging_server" in r2["metrics"]["signals_by_outcome"]
