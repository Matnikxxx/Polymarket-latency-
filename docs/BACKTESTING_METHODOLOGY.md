# Backtesting methodology

The backtester is **event-driven**. It replays individual events through the same
`Engine`, strategies, `RiskManager` and `PaperBroker` as live sessions. It does not use
candles for decisions.

## Data sources and fidelity

| Source | Fidelity | Content |
|---|---|---|
| `recorded` | **full** | This system's own live recordings: every exchange tick, Chainlink update, Polymarket book update and market state, with original receive times. |
| `approximate` | **approximate** (labelled on every result) | Public history: Binance aggTrades (tick level), Polymarket `/prices-history` (about 1 minute), Gamma market metadata. |

Approximate mode is needed because **no public source provides historical Polymarket
order-book depth or historical Chainlink Data Streams values.** It fills the gaps with
disclosed assumptions:

- Book: one level each side at price ± `backtest.approx_half_spread` (0.01), size
  `approx_max_fill_shares` (50), plus `approx_extra_slippage` (0.005).
- Polymarket prices change only at the history points. Reaction speed in this mode is
  bounded by that sampling, so latency results from approximate mode are **not** latency
  measurements.
- Chainlink is proxied by the Binance price, labelled `estimated`.
- Because only one venue is available, `min_healthy_exchanges` and `min_confirmations`
  are set to 1 for this mode (recorded in the result).

Approximate results can reject a strategy (if it loses even with an easy book), but
cannot confirm one.

## No look-ahead

- Events are merged in receive-time order (heap merge over Parquet parts). Ties:
  markets, ticks, references, books.
- Strategies see only state built from past events.
- Orders are filled `order_latency_ms` after the decision, against the book at that time.
- Market outcomes are known only after `end_ts`. Unresolved positions at the end of a
  backtest are valued at the executable bid, never at an assumed outcome.
- Parameter search uses training folds only. Test folds are never used to choose.

## Costs

Taker fee per fill level (Polymarket formula, per-duration rate), spread (we buy the
ask and sell the bid), depth (orders walk levels and can fill partially), slippage
buffer in the edge, IOC remainder cancelled. The cost breakdown (fees, spread cost,
slippage vs. decision price) is reported per strategy.

## Benchmarks

`no_trade` (flat equity) and `benchmark_buy_up_hold` (buy Up at the first ask of each
market and hold to settlement, same fees) run on the same events.

## Walk-forward (`research/parameter_optimizer.py`)

1. Split events by time into K folds (no overlap, no shuffling).
2. For fold i = 1..K−1: choose the parameter set with the best training score on folds
   before i (net profit with a minimum trade count), then run it once on fold i.
3. Out-of-sample metrics = concatenation of fold-i results only.
4. Verdict: `INSUFFICIENT_DATA`, `NOT_PROFITABLE`, `INCONCLUSIVE` or
   `PROMISING_OUT_OF_SAMPLE` (rules in the strategy docs).

Every run is saved to the experiment registry (`data/research/experiments.jsonl`) with
config hash, data range, parameters and metrics, so results can be reproduced.

## Metrics

Net profit, return %, win rate, profit factor, expectancy, average win/loss, max
drawdown (absolute and %), Sharpe and Sortino (per-trade, not annualised), average
hold time, max consecutive losses, fees paid, trades per day, exposure, signals by
outcome (entries and every rejection reason), PnL split into latency and momentum parts.

## Determinism

Same events and config give identical results (tested in `tests/backtesting`).
