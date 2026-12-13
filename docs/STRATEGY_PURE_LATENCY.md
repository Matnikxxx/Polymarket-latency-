# Strategy 1 research: pure latency arbitrage (`pure_latency`)

Status: **hypothesis under test.** No profitability claim is made. The verdict comes
from `btcpm research` out-of-sample walk-forward results only.

## 1. Hypothesis

BTC spot moves first on the most liquid exchanges. The Polymarket BTC Up/Down order
books update later, because market makers must see the move, recompute, cancel and
re-quote. If that gap is longer than our own reaction time (feed delivery + decision +
order latency) and the mispricing is larger than the costs, buying the outcome the move
favours at the stale ask and selling after the reprice earns the difference.

The strategy assumes **nothing about future BTC direction.** Fair value uses zero drift.
It only bets that Polymarket will converge to where the already-observed BTC price
implies it should be.

## 2. Why the gap could exist

- Market makers on Polymarket quote from their own feeds and rate-limit their updates.
- 5 m and 15 m markets settle on Chainlink, which publishes on its own cadence. A quoter
  watching Chainlink (instead of exchanges) is late by the Chainlink lag.
- The Polymarket match engine and WS delivery add their own delay.

## 3. Why it could fail

- Market makers may already react faster than we can (our order latency alone is
  ≈ 300 ms simulated, more in reality).
- Taker fees peak at p = 0.5 (rate × 0.25 per share). Small moves near 0.5 cannot cover them.
- The ask may vanish before our order arrives (we model this: orders fill against the
  book **at arrival**).
- Spot moves often revert within seconds. The exchange print that triggered the signal
  may not move Chainlink at all.
- Fair-value model error. Volatility or the Chainlink basis may be wrong.

## 4. Signal

1. Confirmed move: |r_leader| ≥ `move_threshold_bps` (6) over `move_lookback_s` (2 s),
   at least `min_confirmations` (2) venues moving ≥ `confirm_threshold_bps` (3) the same way.
2. Market window: `min_time_to_expiry_s` (30) ≤ τ ≤ `max_time_to_expiry_s` (900).
3. Fair probability from the settlement model with **μ = 0**:

       fair_Up = P( A ≥ K ),  A ~ t₅( S_t , σ_A ),  S_t = composite × e^basis

4. Executable entry price = VWAP of the sweep for the target size.
5. Net edge (per share):

       edge = fair − VWAP − f(VWAP) − f(fair) − slippage_buffer
       f(p)  = rate × p(1 − p)              (rate 0.05 for 5 m / 15 m)

6. Enter if edge ≥ `min_expected_net_edge` (0.02) and every risk check passes.

Example: τ = 600 s, σ = 30 USD/√s, so σ_A ≈ 735 USD. A +60 USD jump moves
fair_Up from 0.50 to about 0.53. Fees at 0.5 are 2 × 0.0125 = 0.025, slippage 0.005,
threshold 0.02. The ask would have to stay at ≤ 0.48 for an entry. Small moves far from
expiry therefore do not trade. That is intended: the cost wall is real.

## 5. Exits (first that fires)

| Exit | Rule |
|---|---|
| `expiry_protection` | τ ≤ `expiry_exit_s` (20 s) |
| `stale_data_exit` | fresh venues < `min_healthy_exchanges` |
| `liquidity_exit` | bid side can absorb < 50 % of the position |
| `stop_loss` | mark − entry ≤ −`stop_loss` (0.06) |
| `max_hold` | held ≥ min(`max_hold_s` 60, risk `max_holding_s`) |
| `profit_target` | mark − entry ≥ `profit_target` (0.04) |
| `repriced` | executable bid ≥ fair − `exit_reprice_buffer` (0.01): latency captured |
| `edge_gone` | fair < entry price |
| `signal_reversal` | composite moved ≥ `reversal_bps` (4) against the position over the lookback |

The mark is the executable bid VWAP for the position size, never the mid.

## 6. Measurements that decide the question

- Polymarket first reaction and 80 % reprice lag after a confirmed move
  (`LATENCY_RESEARCH.md`). If the median opportunity window is shorter than our order
  latency, the strategy cannot work as a taker.
- Edge at decision vs. realised PnL per trade (fill degradation).
- Share of signals rejected by fees, spread or liquidity (`signals_by_outcome`).
- Out-of-sample net profit, profit factor and positive-fold count after costs.

## 7. Parameters searched

`move_threshold_bps`, `confirm_threshold_bps`, `min_confirmations`, `move_lookback_s`,
`exit_reprice_buffer`, `profit_target`, `stop_loss`, `max_hold_s`. Grid in
`research/parameter_optimizer.py`. Parameters are chosen on training folds only and
evaluated on the next fold.

## 8. Verdict rules

`INSUFFICIENT_DATA` below the minimum out-of-sample trade count or folds.
`NOT_PROFITABLE` if out-of-sample net profit ≤ 0. `INCONCLUSIVE` if positive but not
in most folds. `PROMISING_OUT_OF_SAMPLE` only if positive in most folds with enough
trades. Even then, it is a paper result: real latency, queue position and fills differ.
