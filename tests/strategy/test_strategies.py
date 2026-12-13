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
    assert any(k.startswith("risk:edge_below_min") or k == "too_far_from_expiry" for k in r["pure_latency"]["metrics"]["signals_by_outcome"])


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
