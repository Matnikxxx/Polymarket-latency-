# Strategy methodology (common to both strategies)

Both strategies share one pipeline. They differ only in the entry filter, the fair
value drift and the exit rules. Details per strategy:
[pure latency](STRATEGY_PURE_LATENCY.md), [latency + momentum](STRATEGY_LATENCY_MOMENTUM.md).

## 1. Move detection (`strategies/signal_engine.py: detect_move`)

For each fresh venue (message within `feed_health.stale_after_s`) compute the return
over `move_lookback_s`:

    r_v = 10^4 × (mid_v(t) / mid_v(t − L) − 1)   [bps]

- Leader = venue with the largest |r_v|. No signal unless |r_leader| ≥ `move_threshold_bps`.
- Direction d = sign(r_leader).
- Confirmations = venues with d × r_v ≥ `confirm_threshold_bps`. Need ≥ `min_confirmations`.
  This rejects single-venue glitches and isolated prints.

## 2. Settlement prediction (`prediction/`)

Each market has a threshold K (the "price to beat") and a settlement reference
(Chainlink BTC/USD for 5 m/15 m, Binance BTCUSDT 1 h candle for hourly; parsed from
the market rules). The current reference value is the **nowcast**:

    S_t = composite_t × exp(basis_t)

`composite_t` is the median of basis-adjusted venue mids. `basis_t` is an EWMA of
log(Chainlink / composite) over Chainlink observations. When no Chainlink stream is
available (current state, see API_DOCUMENTATION.md), each market's official
price-to-beat is a Chainlink value at window start, so
`basis ← basis + 0.5 × (log(priceToBeat / composite_start) − basis)`; the reference is
then labelled `reconstructed`. The nowcast lets a faster
exchange move predict the next Chainlink value before Chainlink publishes it.

Settlement value A at expiry T, with τ = T − t, volatility σ (USD/√s, EWMA, floored),
drift μ and averaging window W (0 = point price):

    W = 0:      E[A] = S_t + μτ,            Var[A] = σ²τ
    τ ≥ W:      E[A] = S_t + μ(τ − W/2),    Var[A] = σ²(τ − W + W/3)
    τ < W:      E[A] = (I_obs + S_tτ + μτ²/2)/W,   Var[A] = σ²τ³/(3W²)

    P(Up) = P(A ≥ K)   using a unit-variance Student-t (df = 5) for fat tails.

Ties resolve Up, so the boundary uses ≥. Every input is labelled official,
reconstructed, estimated or missing. No prediction is made if the threshold is missing.

## 3. Opportunity evaluation (`evaluate_market`)

For the outcome in the move direction (Up for d = +1, Down for d = −1):

- Sweep the ask side for `target_shares` up to `best_ask + 0.03` and get the VWAP. Never
  the mid.
- Fees use Polymarket's taker formula: `fee = shares × rate × (p(1−p))^exponent`.
- Net edge per share:

      edge = fair − VWAP − fee_entry(VWAP) − fee_exit(fair) − slippage_buffer

The exit fee is charged at entry time so a trade is taken only if it pays for both legs.

## 4. Risk gate (`risk/risk_manager.py`)

Each entry passes, in order: kill switch; feed health (≥ `min_healthy_exchanges` fresh
venues, Chainlink reference not stale when the market settles on Chainlink, Polymarket
book not stale); open positions < `max_simultaneous_positions`; spread ≤ `max_spread`;
book depth ≥ `min_book_liquidity_usd`; edge ≥ `min_expected_net_edge`; remaining market
exposure under `max_exposure_per_market_usd`. Daily loss ≥ `max_daily_loss_pct` or
drawdown ≥ `max_drawdown_pct` trips the kill switch and flattens all positions.
Size = min(risk budget / per-share risk, `max_position_usd` / price, 50 % of visible
depth), rounded down; below the venue minimum the entry is rejected.

Every decision, including each rejection and its reason, goes to the signal log.

## 5. Execution (`execution/paper_broker.py`)

Market orders are IOC with a protective limit. They arrive after `order_latency_ms`,
walk the book that exists at arrival, can fill partially, and pay taker fees per fill
level. The unfilled rest is cancelled and logged. Limit orders rest, fill only when the
market trades through them (maker, no fee), and expire. Cash is reserved at submission.

## 6. Exits

Shared exits (any strategy): stale data (fresh venues below the minimum), liquidity
(less than half the position can be sold), stop loss, max hold. Strategy exits are
listed in each strategy document. Unsold positions settle at 1 or 0 on the official
resolution.

## 7. Accounting

PnL is split into a **latency** component (from entry to the first mark where Polymarket
repriced, `capture_mark`) and a **momentum** component (the rest). This answers whether
extra holding time added or lost money.
