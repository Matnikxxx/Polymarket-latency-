# Strategy 2 research: latency + momentum (`latency_momentum`)

Status: **hypothesis under test.** No profitability claim is made.

## 1. Hypothesis

Large, fast BTC moves are often the start of a short burst, not a single step: order
flow is one-sided, books thin out, stop orders trigger. If so, after Polymarket has
caught up with the move (the latency profit), part of the position can be held to
earn continuation. The strategy combines:

1. the same latency trigger as strategy 1, and
2. a momentum filter and a drift term in fair value, with exits that cut the hold when
   momentum fades.

## 2. Why it could fail

- Short-horizon BTC returns are close to a random walk. Momentum features may have no
  out-of-sample power. Then the extra holding time only adds variance and fees.
- The filter rejects many latency signals, so it may trade too rarely to measure.
- The drift term makes the model more confident, which buys at higher prices.

The PnL split (latency part vs. momentum part, see `STRATEGY_METHODOLOGY.md` §7) is the
direct test: if the momentum part is negative out of sample, the hypothesis fails.

## 3. Momentum features (`prediction/momentum_model.py`)

Computed on the composite mid and per-venue data, horizons short s = 2 s, medium
m = 10 s, long l = 60 s:

| Feature | Definition |
|---|---|
| roc_s, roc_m, roc_l | return over each horizon (bps) |
| accel | roc_s/s − roc_m/m (bps/s) |
| trade_imbalance | (buy vol − sell vol)/(total) over s, aggressor side |
| vol_accel | traded volume rate over s ÷ rate over l |
| ob_imbalance | mean (bid qty − ask qty)/(sum) at the top of book |
| vol_expansion | realised vol over m ÷ realised vol over l |
| persistence | share of 1 s steps over m with the sign of roc_m |
| agreement | share of fresh venues whose short return has the sign of roc_s |
| reversal | 1 if roc_s and roc_m disagree and |roc_s| > 0.5 |roc_m| |

Score in [−1, 1], d = sign(roc_s):

    score = 0.35 tanh(roc_s/5) + 0.15 tanh(accel/2)
          + 0.15 trade_imbalance × min(vol_accel, 3)/3 + 0.10 ob_imbalance
          + 0.15 d(2 persistence − 1) + 0.10 d agreement
    score ×= 0.5 if reversal

Drift estimate (return per second), trusted only as far as moves persist:

    drift = (roc_m / 10⁴ / m) × max(0, 2 persistence − 1)

## 4. Entry

1. Same move confirmation and market-window rules as strategy 1
   (`min_time_to_expiry_s` 45).
2. Filter: reject if `reversal`, or if score × direction < `momentum_min_score` (0.25).
3. Fair value uses μ = `drift_shrink` (0.3) × drift × S_t. The shrink keeps most of the
   weight on the zero-drift model.
4. Same net-edge formula and risk gate as strategy 1.

## 5. Exits (first that fires)

| Exit | Rule |
|---|---|
| hold to settlement | τ ≤ `expiry_exit_s` (15 s) and zero-drift fair ≥ `hold_to_settlement_prob` (0.97) |
| `expiry_protection` | τ ≤ 15 s otherwise |
| shared exits | stale data, liquidity, `stop_loss` (0.07), max hold (180 s, capped by risk `max_holding_s`) |
| `trailing_stop` | peak gain ≥ 0.03 and mark fell ≥ `trailing_stop` (0.03) from peak |
| `profit_target` | gain ≥ 0.10 |
| `momentum_reversal` | reversal flag and roc_s against the position ≥ `reversal_bps` (5) |
| `latency_capture_partial` | Polymarket repriced (bid ≥ zero-drift fair − buffer) and momentum still strong (score × dir ≥ `hold_score` 0.2, drift fair > mark): sell `partial_exit_fraction` (50 %) once, hold the rest |
| `latency_capture` | repriced and momentum not strong: sell all |
| `momentum_deterioration` | score × dir < `exit_score` (0) after the lookback |
| `edge_gone` | drift fair < entry price |

Risk limits, the kill switch and stops always take precedence over momentum.

## 6. Measurements that decide the question

- Momentum PnL component, out of sample, per fold.
- Post-move return (`post_ret_bps` in the latency monitor) conditional on the score:
  does a high score predict continuation over 10 to 60 s?
- Comparison with strategy 1 on the same events: trades, win rate, average hold,
  drawdown, profit factor.

## 7. Parameters searched

`momentum_min_score`, `drift_shrink`, `hold_score`, `partial_exit_fraction`,
`trailing_stop`, `profit_target`, `stop_loss`, `max_hold_s`, plus the move-detection
parameters. Same walk-forward and verdict rules as strategy 1.
