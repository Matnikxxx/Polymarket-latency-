"""Command-line interface. PAPER ONLY: no command can place a real order.

  btcpm live       --duration-min 60          live paper session (both strategies)
  btcpm monitor    --duration-min 5           feeds + latency only (connectivity check)
  btcpm stop                                  request graceful stop of a running session
  btcpm reset-kill                            clear kill switches
  btcpm collect    --start D --end D          historical data collection
  btcpm backtest   --source recorded|approximate
  btcpm research   --source recorded|approximate --folds 4 --samples 30
  btcpm report     --out site/data            build dashboard data
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

from .config import load_settings
from .storage.state_manager import StateManager, atomic_write_json


def _setup_logging(level: str) -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("websockets").setLevel(logging.WARNING)


def _events(settings, args) -> tuple[list, str, bool, str]:
    from .backtesting.event_replay import approximate_events, list_sessions, replay_recording
    if args.source == "recorded":
        root = settings.data_path / "recordings"
        sessions = [root / s for s in args.sessions] if args.sessions else list_sessions(root)
        if not sessions:
            raise SystemExit("no recorded sessions found in data/recordings (run `btcpm live` first)")
        ev = replay_recording(sessions)        # streamed: recordings can exceed memory
        return ev, "recorded", False, ",".join(p.name for p in sessions)
    from .research.historical_collector import load_history
    trades, prices, markets = load_history(settings.data_path / "historical", args.start, args.end, args.duration)
    if trades.empty or not markets:
        raise SystemExit("no historical data for that range (run `btcpm collect` first)")
    if prices.empty:
        # without real Polymarket prices there is no book to trade against: refuse a meaningless 0-trade result
        raise SystemExit("no Polymarket price history for that range (see coverage_report.json errors); "
                         "approximate backtest impossible, use --source recorded")
    b = settings.backtest
    ev = list(approximate_events(trades, prices, markets, b.approx_half_spread, b.approx_max_fill_shares))
    return ev, "approximate", True, f"{args.start}..{args.end}:{args.duration}"


def cmd_backtest(settings, args) -> dict:
    from .backtesting.portfolio_simulator import run_backtest
    from .research.experiment_manager import ExperimentRegistry
    from .research.statistical_analysis import from_backtest, from_moves
    ev, fid, approx, ds = _events(settings, args)
    strategies = args.strategies.split(",") if args.strategies else None
    lat = args.latency_ms / 1000 if args.latency_ms is not None else None
    r = run_backtest(settings, ev, fid, strategies, latency_s=lat, approx_overrides=approx)
    r["dataset"] = ds
    if approx:
        r["disclosure"] = ("APPROXIMATE: no historical order book or local receipt times. Book = 1 level at "
                           f"price-history +/- {settings.backtest.approx_half_spread} with {settings.backtest.approx_max_fill_shares} shares; "
                           "Chainlink replaced by an exchange-price proxy (estimated); single-venue confirmation allowed. "
                           "Latency-arbitrage results from this mode are NOT evidence of a real edge.")
    reg = ExperimentRegistry(settings.data_path)
    for n, x in r["strategies"].items():
        if n in settings.strategies:
            reg.record(n, r["params"][n], ds, fid, "full", x["metrics"], "backtest")
    rd = settings.data_path / "research"
    atomic_write_json(rd / "latest_backtest.json", _slim({k: v for k, v in r.items() if k != "moves"}))
    moves = r.pop("moves", [])
    prev = {}
    if (rd / "research_report.json").exists():
        prev = json.loads((rd / "research_report.json").read_text())
    prev.update({"generated_at": time.time(), "dataset": ds, "fidelity": fid,
                 "moves": from_moves(moves, settings.paper.order_latency_ms / 1000),
                 "backtest_questions": from_backtest(r)})
    atomic_write_json(rd / "research_report.json", prev)
    return r


def _slim(r: dict) -> dict:
    out = dict(r)
    out["strategies"] = {n: {**x, "trades": x.get("trades", [])[-2000:], "equity_curve": x.get("equity_curve", [])[-3000:],
                             "drawdown": x.get("drawdown", [])[-3000:]} for n, x in r["strategies"].items()}
    lat = dict(r["latency"])
    lat["recent"] = lat.get("recent", [])[-50:]
    out["latency"] = lat
    return out


def cmd_stress(settings, args) -> dict:
    """Replay the newest recorded sessions under slower orders and worse fills (one session at a time)."""
    from .backtesting.event_replay import list_sessions, replay_recording
    from .backtesting.portfolio_simulator import run_backtest
    sessions = list_sessions(settings.data_path / "recordings")[-args.last:]
    if args.pick is not None:                  # one session per job when run as a parallel matrix
        sessions = sessions[args.pick:args.pick + 1]
    if not sessions:
        raise SystemExit("no recorded sessions found")
    grid = [(float(l), float(s)) for l in args.latencies.split(",") for s in args.slippages.split(",")]
    keys = ("total_trades", "winning_trades", "net_profit", "fees_paid", "gross_profit", "gross_loss")
    rows = []
    for lat_ms, slip in grid:
        s = settings.model_copy(deep=True)
        s.paper.taker_slippage = slip
        row = {"latency_ms": lat_ms, "taker_slippage": slip, "strategies": {}}
        for d in sessions:
            r = run_backtest(s, replay_recording([d]), "recorded", benchmark=False, latency_s=lat_ms / 1000)
            for n, x in r["strategies"].items():
                acc = row["strategies"].setdefault(n, dict.fromkeys(keys, 0.0))
                for k in keys:
                    acc[k] += x["metrics"].get(k) or 0.0
            print(f"latency {lat_ms:.0f} ms, slippage {slip}: {d.name} done", flush=True)
        for acc in row["strategies"].values():
            acc["win_rate"] = acc["winning_trades"] / acc["total_trades"] if acc["total_trades"] else None
        rows.append(row)
        print(json.dumps(row, default=str), flush=True)
        out = {"generated_at": time.time(), "sessions": [d.name for d in sessions], "grid": rows,
               "complete": len(rows) == len(grid)}
        atomic_write_json(settings.data_path / "research" / args.out, out)   # partial results survive a timeout
    return out


def cmd_fill_check(settings, args) -> dict:
    from .backtesting.event_replay import list_sessions
    from .research.fill_reality import analyze
    sessions = list_sessions(settings.data_path / "recordings")[-args.last:]
    if args.pick is not None:                 # 0 = newest; one session per parallel job
        sessions = sessions[::-1][args.pick:args.pick + 1]
        if not sessions:
            print("no recorded session at this position")
            return {}
    if args.reversal_pause_s is not None:
        settings.strategies[args.strategy].reversal_pause_s = args.reversal_pause_s
    if args.order_latency_ms is not None:
        settings.paper.order_latency_ms = args.order_latency_ms
    if args.replay:      # grade trades the CURRENT config makes on the recordings
        from .backtesting.event_replay import replay_recording
        from .backtesting.portfolio_simulator import run_backtest
        trades = []
        for d in sessions:
            r = run_backtest(settings, replay_recording([d]), "recorded", [args.strategy], benchmark=False)
            trades += r["strategies"][args.strategy]["trades"]
            print(f"replayed {d.name}: {len(trades)} trades so far", flush=True)
    else:                # grade the live paper trades
        trades = json.loads((settings.data_path / "state" / f"{args.strategy}.json").read_text())["account"]["trades"]
    out = {"generated_at": time.time(), "strategy": args.strategy, "source": "replay" if args.replay else "live",
           "reversal_pause_s": settings.strategies[args.strategy].reversal_pause_s,
           "order_latency_ms": settings.paper.order_latency_ms,
           "sessions": [d.name for d in sessions], "net_profit": sum(t["pnl"] for t in trades),
           **analyze(trades, sessions)}
    atomic_write_json(settings.data_path / "research" / (args.out or ("fill_check_replay.json" if args.replay else "fill_check.json")), out)
    print(json.dumps({k: v for k, v in out.items() if k != "trades"}, indent=1, default=str))
    return out


def cmd_maker_study(settings, args) -> None:
    import asyncio
    import gzip
    import json
    import time

    from .research.maker_study import collect, grade
    rec = asyncio.run(collect(args.minutes))
    out = settings.data_path / "research" / "maker"
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(rec["start"]))
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{stamp}.raw.json.gz").write_bytes(gzip.compress(json.dumps(rec).encode()))
    res = grade(rec)
    atomic_write_json(out / f"{stamp}.json", res)
    for name in ("switch", "stay"):
        print(name, {k: round(v, 2) for k, v in res[name].items() if k != "markets"}, "spells", len(res[name]["markets"]))


def cmd_slow_study(settings, args) -> None:
    import asyncio

    from .research.slow_study import collect
    out = asyncio.run(collect(args.month))
    atomic_write_json(settings.data_path / "research" / "slow" / f"{args.month}.json", out)
    print(args.month, "markets", len(out["markets"]), "failed", out["failed"])


def cmd_hold_study(settings, args) -> dict:
    from .backtesting.event_replay import list_sessions, replay_recording
    from .research.hold_study import observe, summarize
    sessions = list_sessions(settings.data_path / "recordings")[::-1][args.pick:args.pick + 1]   # 0 = newest
    if not sessions:
        print("no recorded session at this position")
        return {}
    rows = observe(settings, replay_recording(sessions))
    out = {"generated_at": time.time(), "session": sessions[0].name, "summary": summarize(rows), "rows": rows}
    atomic_write_json(settings.data_path / "research" / (args.out or "hold_study.json"), out)
    print(json.dumps(out["summary"], indent=1))
    return out


def cmd_research(settings, args) -> dict:
    from .backtesting.portfolio_simulator import run_backtest
    from .research.experiment_manager import ExperimentRegistry
    from .research.parameter_optimizer import optimize, split_by_time
    from .research import statistical_analysis as sa
    ev, fid, approx, ds = _events(settings, args)
    # shortcut: walk-forward folds hold every event in memory; stream folds if recordings outgrow the runner
    ev = list(ev)
    reg = ExperimentRegistry(settings.data_path)
    folds = split_by_time(ev, [1 / args.folds] * args.folds)
    study = f"wf-{int(time.time())}"
    out = {"generated_at": time.time(), "dataset": ds, "fidelity": fid, "folds": args.folds, "study": study, "results": {}}
    for strat in (args.strategies.split(",") if args.strategies else ["pure_latency", "latency_momentum"]):
        out["results"][strat] = optimize(settings, folds, strat, n_samples=args.samples, fidelity=fid, dataset=ds,
                                         registry=reg, study=study, approx=approx, min_trades=args.min_trades,
                                         progress=lambda m: print(f"[{strat}] {m}", flush=True))
    atomic_write_json(settings.data_path / "research" / "latest_optimization.json", out)
    # statistical questions on the full dataset (default parameters)
    full = run_backtest(settings, ev, fid, approx_overrides=approx)
    eng_moves = full.get("moves", [])
    report = {"generated_at": time.time(), "dataset": ds, "fidelity": fid,
              "moves": sa.from_moves(eng_moves, settings.paper.order_latency_ms / 1000),
              "backtest_questions": sa.from_backtest(full)}
    if fid == "recorded":
        from .backtesting.event_replay import list_sessions
        ticks, refs = sa.load_recordings(list_sessions(settings.data_path / "recordings"))
        if not ticks.empty:
            report["price_discovery"] = sa.price_discovery(ticks)
            report["chainlink"] = sa.chainlink_lag(ticks, refs) if not refs.empty else {"n": 0}
    atomic_write_json(settings.data_path / "research" / "research_report.json", report)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser("btcpm", description="BTC/Polymarket latency research - PAPER ONLY")
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("live", "monitor"):
        p = sub.add_parser(name)
        p.add_argument("--duration-min", type=float, default=60)
        p.add_argument("--no-record", action="store_true")
        p.add_argument("--strategies", default=None)
        p.add_argument("--checkpoint-s", type=float, default=60)
    sub.add_parser("stop")
    sub.add_parser("reset-kill")
    p = sub.add_parser("collect")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--durations", default=None)
    p.add_argument("--no-ticks", action="store_true")
    p.add_argument("--no-coinbase-ticks", action="store_true")
    for name in ("backtest", "research"):
        p = sub.add_parser(name)
        p.add_argument("--source", choices=["recorded", "approximate"], default="recorded")
        p.add_argument("--sessions", nargs="*")
        p.add_argument("--start")
        p.add_argument("--end")
        p.add_argument("--duration", default="15m")
        p.add_argument("--strategies", default=None)
        p.add_argument("--latency-ms", type=float, default=None)
        p.add_argument("--folds", type=int, default=4)
        p.add_argument("--samples", type=int, default=30)
        p.add_argument("--min-trades", type=int, default=5)
    p = sub.add_parser("stress")
    p.add_argument("--last", type=int, default=2, help="newest N recorded sessions")
    p.add_argument("--latencies", default="300,1000,2000", help="order latency grid, ms")
    p.add_argument("--slippages", default="0,0.01", help="extra per-share taker cost grid")
    p.add_argument("--pick", type=int, default=None, help="only the k-th of the newest N sessions")
    p.add_argument("--out", default="stress_test.json", help="file under data/research/")
    p = sub.add_parser("fill-check")
    p.add_argument("--last", type=int, default=2)
    p.add_argument("--strategy", default="pure_latency")
    p.add_argument("--replay", action="store_true", help="grade trades of a replay with the current config")
    p.add_argument("--pick", type=int, default=None, help="only the Nth newest session (0 = newest)")
    p.add_argument("--reversal-pause-s", type=float, default=None, help="with --replay: override the pause setting")
    p.add_argument("--order-latency-ms", type=float, default=None, help="with --replay: override the order delay")
    p.add_argument("--out", default=None, help="file under data/research/")
    p = sub.add_parser("maker-study")
    p.add_argument("--minutes", type=int, default=340)
    p = sub.add_parser("slow-study")
    p.add_argument("--month", required=True, help="YYYY-MM of the scheduled end")
    p = sub.add_parser("hold-study")
    p.add_argument("--pick", type=int, default=0, help="the Nth newest recorded session (0 = newest)")
    p.add_argument("--out", default=None, help="file under data/research/")
    p = sub.add_parser("report")
    p.add_argument("--out", default="site/data")
    args = ap.parse_args(argv)
    settings = load_settings(args.config)
    _setup_logging(settings.log_level)

    if args.cmd in ("live", "monitor"):
        from .runtime.session import LiveSession
        sess = LiveSession(settings, args.duration_min * 60, record=not args.no_record,
                           strategies=args.strategies.split(",") if args.strategies else None,
                           checkpoint_s=args.checkpoint_s, monitor_only=args.cmd == "monitor")
        summary = asyncio.run(sess.run())
        print(json.dumps(summary, indent=1, default=str))
    elif args.cmd == "stop":
        StateManager(settings.data_path).set_control(stop_requested=True)
        print("stop requested")
    elif args.cmd == "reset-kill":
        sm = StateManager(settings.data_path)
        for f in (settings.data_path / "state").glob("*.json"):
            st = sm.load_strategy(f.stem)
            if st and "kill" in st:
                st["kill"] = {"tripped": False, "reason": "", "since": None, "flatten": False}
                sm.save_strategy(f.stem, st)
        sm.set_control(stop_requested=False)
        print("kill switches cleared")
    elif args.cmd == "collect":
        from .research.historical_collector import HistoricalCollector
        hc = HistoricalCollector(settings)
        rep = asyncio.run(hc.run(args.start, args.end, args.durations.split(",") if args.durations else None,
                                 ticks=not args.no_ticks, coinbase_ticks=not args.no_coinbase_ticks))
        print(json.dumps({k: v for k, v in rep.items() if k != "coverage"}, indent=1, default=str)[:4000])
        for c in rep["coverage"]:
            print(c)
    elif args.cmd == "fill-check":
        cmd_fill_check(settings, args)
    elif args.cmd == "maker-study":
        cmd_maker_study(settings, args)
    elif args.cmd == "slow-study":
        cmd_slow_study(settings, args)
    elif args.cmd == "hold-study":
        cmd_hold_study(settings, args)
    elif args.cmd == "stress":
        cmd_stress(settings, args)
    elif args.cmd == "backtest":
        r = cmd_backtest(settings, args)
        for n, x in r["strategies"].items():
            m = x["metrics"]
            print(f"{n:28s} trades={m.get('total_trades')} net={m.get('net_profit')} roi%={m.get('net_roi_pct')}")
        if r.get("disclosure"):
            print(r["disclosure"])
    elif args.cmd == "research":
        out = cmd_research(settings, args)
        for n, x in out["results"].items():
            print(n, json.dumps(x["oos"], default=str))
    elif args.cmd == "report":
        from .dashboard.snapshot import build_site_data
        build_site_data(settings.data_path, Path(args.out), settings)
        print(f"dashboard data written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
