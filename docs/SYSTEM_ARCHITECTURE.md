# System architecture

The whole system is one Python package, `btcpm` (`src/btcpm`). Live trading, backtests
and research all run the **same engine and the same strategy code**. Only the event
source and the clock differ.

```
                  +-------------------- event sources --------------------+
 live:  WS feeds (5 exchanges) | Polymarket market WS + REST | RTDS Chainlink | Gamma discovery
 replay: recorded Parquet sessions (full fidelity) | approximate history (disclosed synthetic book)
                  +--------------------------+----------------------------+
                                             | Tick / RefTick / BookEvent / MarketEvent (events.py)
                                             v
   +-------------------------------- Engine (engine.py) ---------------------------------+
   | ExchangeState per venue, Composite (median basis-adjusted mid), VolEstimator,       |
   | ReferenceState (Chainlink + basis nowcast), OutcomeBooks, Markets, LatencyMonitor   |
   | SettlementPredictor, MomentumModel                                                  |
   |   -> strategies (independent accounts) -> RiskManager -> PaperBroker                |
   +--------------------------------------------------------------------------------------+
            | trades, signals, rejections, equity, latency moves
            v
   StateManager (data/state/*.json, *.jsonl)  EventRecorder (data/recordings/<session>/)
            |
            v
   dashboard/snapshot.py -> site/data/snapshot.json -> static site (Pages) / Streamlit
```

## Packages

| Path | Role |
|---|---|
| `config.py` | Pydantic settings from `config/*.yaml`. Rejects any mode except `paper`. |
| `events.py` | The four event types. Every event has `recv_ts` (local receive time) and, where the venue provides it, `exch_ts`. |
| `feeds/` | `WSFeed` run loop (URL failover, exponential backoff with jitter, app-level ping, stale timeout, dedup, sequence gap detection, graceful stop), timestamp parsing, clock offset monitor, per-venue state and the composite price. |
| `exchanges/` | Binance, Coinbase Advanced Trade, OKX, Bybit, Kraken: WS parsers (trades + best bid/offer or L2), REST server time and candles, Binance bulk history. |
| `polymarket/` | Market discovery from Gamma by deterministic slug, rule parsing, CLOB REST (book, fee rate, price history, resolution), market WS feed, `OutcomeBook` with sweep/VWAP. |
| `chainlink/` | RTDS Chainlink BTC/USD stream, TWAP/step-integral, Chainlink basis and nowcast, optional on-chain aggregator cross-check. |
| `prediction/` | Settlement distribution model, per-market settlement predictor, momentum features and score. |
| `latency/` | Move detection, per-venue reaction lags, Polymarket repricing times, statistics and lead-lag cross-correlation. |
| `strategies/` | Shared move detector and opportunity evaluator, base strategy (entry pipeline, exits, signal log), the two strategies. |
| `risk/` | Position sizing, kill switch, `RiskManager` (feed health, spread, liquidity, edge, exposure, daily loss, drawdown). |
| `execution/` | Paper orders, accounts and positions, `PaperBroker` (latency, book walking, partial fills, fees, expiry, settlement). |
| `backtesting/` | Recorded replay, approximate history replay, backtest runner, metrics, cost breakdown. |
| `research/` | Historical collector, experiment registry, walk-forward optimizer, statistical analysis. |
| `storage/` | Parquet recorder, atomic JSON state, DuckDB helpers. |
| `runtime/session.py` | Live session orchestration: tasks, checkpoints, deadline, stop flag, shutdown. |
| `dashboard/` | Snapshot builder for the static site, Streamlit app. |
| `cli.py` | `btcpm` command. |

## Time and look-ahead

- The engine clock is the event's `recv_ts`. In replay, events are merged in `recv_ts`
  order. A strategy never sees an event before its receive time.
- Ties at the same timestamp are ordered markets, exchange ticks, reference ticks,
  books. This is fixed so results are deterministic.
- Orders reach the simulated exchange `order_latency_ms` after the decision. They fill
  against the book **at arrival**, not the book the strategy saw.
- Market outcomes are applied only after the market's end time.

## Independence of the two strategies

Each strategy has its own `Account` (cash = `initial_capital × capital_fraction`), its
own `RiskManager` and kill switch, its own signal log and its own persisted state file.
They share only read-only market data. One strategy's losses cannot block the other.

## Persistence

`data/state/<strategy>.json` holds account, positions, kill-switch state and counters.
It is written atomically (temp file + rename) at each checkpoint and on shutdown. In
GitHub Actions, `scripts/persist_state.sh` commits `data/state`, research results and
the recordings index to the `paper-state` branch. `scripts/restore_state.sh` restores
them at the start of the next run. Large recordings go to the Actions cache and artifacts.

## Live session lifecycle

1. Restore state. Start feeds, discovery, resolution polling, clock probes.
2. Every 100 ms (`engine.eval_interval_ms`) the engine evaluates strategies and the broker.
3. Every `--checkpoint-s` seconds: save state, flush recordings, check the stop flag.
4. Stop on deadline, stop flag, SIGINT/SIGTERM or the kill switch flattening.
   Open positions are kept (they settle on the next run) unless the kill switch flattens.
5. Final checkpoint, session summary to `data/state/sessions.jsonl`.
