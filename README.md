# BTC Polymarket latency research & paper-trading system

**PAPER ONLY.** This system never places real orders. It has no order-signing code,
needs no trading keys and refuses to start in any mode other than `paper`
(`config/settings.yaml: mode: paper` is validated at load).

It measures whether exchange BTC prices (Binance, Coinbase, OKX, Bybit, Kraken) move
before Polymarket's BTC Up/Down markets (5 minute, 15 minute, hourly) reprice, and tests
two independent strategies that try to exploit the gap:

1. **Pure latency arbitrage** (`pure_latency`): enter when a confirmed BTC move makes
   the model probability exceed Polymarket's executable ask by more than all costs.
   Exit as soon as Polymarket reprices.
2. **Latency + momentum** (`latency_momentum`): same trigger, plus a momentum
   filter. It sells part of the position at repricing and holds the rest while
   momentum continues.

Nothing here claims either strategy is profitable. The research engine gives a verdict
only from out-of-sample walk-forward results. See
[docs/STRATEGY_PURE_LATENCY.md](docs/STRATEGY_PURE_LATENCY.md) and
[docs/STRATEGY_LATENCY_MOMENTUM.md](docs/STRATEGY_LATENCY_MOMENTUM.md).

## Result (stopped 2026-12-28)

Live paper sessions of `pure_latency` stopped after 27 sessions. The edge did not hold up:

| Net paper result, USD | Best | Realistic | Worst |
|---|---|---|---|
| 19 sessions, 2026-12-15 to 12-23 | +276.84 | +144.93 | −79.67 |
| Last 8 sessions, 2026-12-23 to 12-28 | −47.33 | −46.96 | −93.92 |

"Realistic" counts only trades that real Polymarket trades confirm; "worst" prices every fill 1 cent worse. The worst case
lost money even in the good period. The cause of the change is not proven. See the
[P&L ledger](docs/PNL_LEDGER.md) and [verification status](docs/VERIFICATION_STATUS.md).
Saved for a retest as [1st polymarket latency](docs/saved_ideas/1st-polymarket-latency/README.md).

## What runs where

| Part | Where | Cost |
|---|---|---|
| Live paper sessions, data recording | GitHub Actions (manual dispatch, max ~5h50m per run) | free minutes |
| Research, backtests, data collection | GitHub Actions or local | free |
| Static dashboard | GitHub Pages (or the `dashboard` artifact, or local) | free |
| Interactive dashboard | Streamlit (local or Streamlit Community Cloud) | free |
| State (accounts, trades, recordings index) | `paper-state` git branch | free |

No paid infrastructure and no payment card are needed. No workflow runs on a schedule.

## Quick start (local)

```bash
python3 -m pip install -e ".[dev]"
python3 -m pytest -q                       # deterministic test suite (no network)
btcpm live --duration-min 30               # live paper session (needs exchange/Polymarket network access)
btcpm report                               # build site/data/snapshot.json for the dashboard
python3 -m http.server -d site 8000        # open http://localhost:8000
streamlit run src/btcpm/dashboard/app.py   # interactive dashboard
```

Other commands:

```bash
btcpm monitor --duration-min 30                    # record and measure only, no strategies
btcpm stop                                         # graceful stop of a running local session
btcpm reset-kill                                   # clear a tripped kill switch
btcpm collect --start 2026-11-01 --end 2026-11-07  # historical collection (resumable)
btcpm backtest --source recorded                   # replay recorded live sessions
btcpm backtest --source approximate --start 2026-11-01 --end 2026-11-07 --duration 15m
btcpm research --source recorded --folds 4 --samples 30
```

Data goes to `data/` (override with `BTCPM_DATA_DIR`).

## Operating from GitHub Actions

Open **Actions, then "BTC paper system", then "Run workflow"**, and choose an action:

| Action | What it does |
|---|---|
| `START` / `PAPER_TRADING` | Runs a live paper session for `duration_minutes` (1 to 340). Restores state from `paper-state`, records all events, checkpoints state every few minutes, rebuilds the dashboard. |
| `STOP` | Writes a stop flag to `paper-state`. The running session stops gracefully at its next check (within about 60 s) and saves state. Any run still active after 2 minutes is cancelled. |
| `DATA_COLLECTION` | Collects public history for `start_date`..`end_date` (resumable via checkpoints). |
| `BACKTEST` | Event-driven backtest on `recorded` sessions or `approximate` history. |
| `RESEARCH` | Latency/lead-lag analysis, walk-forward parameter search, out-of-sample verdict. |

One session runs at a time (`concurrency: btcpm-session`). A run that reaches the time
limit stops itself before GitHub's 6 hour limit and persists state. Start a new run to
continue: accounts, positions and kill-switch state carry over.

The dashboard is rebuilt by the `dashboard` workflow after each run and deployed to
GitHub Pages. GitHub Pages for a **private** repository requires a paid plan. On the
free plan, download the `dashboard` artifact and open `index.html`, or use Streamlit.
See [docs/DASHBOARD_GUIDE.md](docs/DASHBOARD_GUIDE.md).

## Credentials

None are needed. All data used is public and read-only. See `.env.example` for optional
settings. If you add any secret later, put it in GitHub Secrets, never in the repository.
The code never logs secret values.

## Documentation

- [System architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Strategy methodology](docs/STRATEGY_METHODOLOGY.md)
- [Strategy 1 research: pure latency arbitrage](docs/STRATEGY_PURE_LATENCY.md)
- [Strategy 2 research: latency + momentum](docs/STRATEGY_LATENCY_MOMENTUM.md)
- [Latency research](docs/LATENCY_RESEARCH.md)
- [Backtesting methodology](docs/BACKTESTING_METHODOLOGY.md)
- [API documentation and decisions](docs/API_DOCUMENTATION.md)
- [Dashboard guide](docs/DASHBOARD_GUIDE.md)
- [Configuration guide](docs/CONFIGURATION_GUIDE.md)
- [Verification status](docs/VERIFICATION_STATUS.md)

## Known limits

- No public historical Polymarket order-book depth exists. Backtests on collected
  history are labelled **APPROXIMATE**. Full-fidelity backtests use this system's own
  live recordings.
- Polymarket moved its public Chainlink price stream to PolyBolt, which requires
  trading-account API credentials. This system does not use them. The Chainlink
  reference is reconstructed from each market's official price-to-beat (see
  docs/API_DOCUMENTATION.md).
- No public historical Chainlink Data Streams values exist. Chainlink history comes
  only from live recordings.
- Binance and Bybit may block US-located runners (HTTP 451/403). The system marks such
  feeds unhealthy, keeps running on the others and reports it.
- Polymarket fees, rules and endpoints change. Fee parameters are config, and market
  rules are parsed per market.
