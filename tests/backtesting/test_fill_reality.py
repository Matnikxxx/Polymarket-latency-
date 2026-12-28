from btcpm.events import BookEvent, MarketEvent
from btcpm.research.fill_reality import analyze
from btcpm.storage.parquet_store import EventRecorder
from tests.fixtures.synthetic import make_market


def test_entries_and_exits_confirmed_only_by_real_trades_at_our_price(tmp_path):
    t0 = 1_800_000_000.0
    m = make_market(t0, "5m")
    rec = EventRecorder(tmp_path, "s1")
    rec.add(MarketEvent(m, t0))
    up = m.up_token
    rec.add(BookEvent(up, "snapshot", t0 + 9.9, t0 + 9.8, bids=[(0.39, 50)], asks=[(0.40, 50)]))   # 100 ms lag
    rec.add(BookEvent(up, "trade", t0 + 11.0, t0 + 10.9, trade_price=0.40, trade_size=30, trade_side="BUY"))  # confirms entry A
    rec.add(BookEvent(up, "trade", t0 + 21.0, t0 + 20.9, trade_price=0.47, trade_size=10, trade_side="SELL"))  # confirms exit A
    rec.add(BookEvent(up, "trade", t0 + 61.0, t0 + 60.9, trade_price=0.55, trade_size=10, trade_side="BUY"))   # above entry B
    rec.close()
    base = {"slug": m.slug, "outcome": "Up", "shares": 25, "exit_reason": "profit_target"}
    trades = [dict(base, entry_ts=t0 + 10, exit_ts=t0 + 20, entry_price=0.40, exit_price=0.45, pnl=1.0),
              dict(base, entry_ts=t0 + 60, exit_ts=t0 + 70, entry_price=0.50, exit_price=0.60, pnl=2.0)]
    r = analyze(trades, [tmp_path / "s1"], lag_sample_every=1)
    assert r["trades_matched"] == 2
    assert r["entry_confirmed_5s_pct"] == 50 and r["exit_confirmed_5s_pct"] == 50
    assert r["pnl_both_legs_confirmed_5s"] == {"trades": 1, "pnl": 1.0, "win_rate": 1.0}
    assert r["pnl_not_both_confirmed_5s"]["pnl"] == 2.0
    assert [t["entry_ok_5s"] and t["exit_ok_5s"] for t in r["trades"]] == [True, False]
    assert abs(r["pnl_1c_worse_per_fill"] - (3.0 - 0.01 * 25 * 2 * 2)) < 1e-9
    assert abs(r["book_lag_s_at_entry"]["median"] - 0.1) < 1e-6


def test_fill_check_cli_grades_replayed_trades(tmp_path, monkeypatch):
    import json
    from btcpm.cli import main
    from tests.fixtures.synthetic import scenario
    rec = EventRecorder(tmp_path / "recordings", "s1")
    for ev in scenario():
        rec.add(ev)
    rec.close()
    monkeypatch.setenv("BTCPM_DATA_DIR", str(tmp_path))
    main(["fill-check", "--last", "1", "--replay"])
    out = json.loads((tmp_path / "research" / "fill_check_replay.json").read_text())
    assert out["source"] == "replay" and out["trades_matched"] == out["trades_total"] > 0
    main(["fill-check", "--last", "1", "--replay", "--order-latency-ms", "0"])
    fast = json.loads((tmp_path / "research" / "fill_check_replay.json").read_text())
    assert (out["order_latency_ms"], fast["order_latency_ms"]) == (300, 0)
    assert abs(out["trades"][0]["entry_ts"] - fast["trades"][0]["entry_ts"] - 0.3) < 0.1


def test_reversal_pause_blocks_entries_only_after_a_reversal_exit():
    from types import SimpleNamespace
    from btcpm.strategies import pure_latency as pl, base_strategy as bs
    from btcpm.config import load_settings
    cfg = load_settings().strategies["pure_latency"].model_copy(update={"reversal_pause_s": 900})
    seen = []

    def entries(reason, now, pause=900):
        s = pl.PureLatencyStrategy(cfg.model_copy(update={"reversal_pause_s": pause}))
        acct = SimpleNamespace(positions={}, trades=[{"exit_reason": reason, "exit_ts": 1000.0}], mark_equity=lambda n: None)
        risk = SimpleNamespace(check_account=lambda a, n: None, kill=SimpleNamespace(tripped=False))
        s.bind(SimpleNamespace(active_markets=lambda: seen.append(now) or []), acct, None, risk)
        seen.clear()
        s.evaluate(now)
        return len(seen)

    move = SimpleNamespace(to_dict=dict, direction=1)
    old, bs.detect_move = bs.detect_move, lambda e, p: (move, "ok")
    try:
        assert entries("signal_reversal", 1899) == 0
        assert entries("signal_reversal", 1901) == 1
        assert entries("profit_target", 1001) == 1
        assert entries("signal_reversal", 1001, pause=0) == 1
    finally:
        bs.detect_move = old
