# Configuration guide

All settings are YAML in `config/`, validated by `src/btcpm/config.py` at start. An
invalid file stops the program with a clear error. Override the directory with
`BTCPM_CONFIG_DIR`, the data directory with `BTCPM_DATA_DIR`.

## `config/settings.yaml`

| Key | Meaning |
|---|---|
| `mode` | Must be `paper`. Any other value is rejected. |
| `polymarket.durations` | Market families to trade/measure: `5m`, `15m`, `1h` |
| `polymarket.discovery_interval_s` | How often Gamma is queried for current/next windows |
| `polymarket.fees.<dur>.rate/exponent` | Taker fee `shares × rate × (p(1−p))^exponent` |
| `polymarket.min_order_shares` | Minimum order size (rejected below) |
| `chainlink.default_twap_seconds` | Averaging window if a market's rules do not state one |
| `chainlink.onchain_check` | Also read the Ethereum aggregator (labelled cross-check only) |
| `engine.eval_interval_ms` | Strategy evaluation period |
| `engine.vol_halflife_s`, `vol_floor_bps_per_sqrt_s` | EWMA volatility and its floor |
| `engine.basis_halflife_s` | Chainlink basis EWMA |
| `engine.record_events` | Record all events to Parquet during live sessions |
| `paper.order_latency_ms` | Simulated decision-to-match delay |
| `paper.slippage_buffer` | Extra per-share cost in the edge calculation |
| `paper.limit_order_ttl_s` | Limit order expiry |
| `backtest.approx_*` | Disclosed synthetic-book assumptions for approximate backtests |
| `strategies.<name>.*` | Strategy parameters (see the strategy documents) |
| `strategies.<name>.capital_fraction` | Share of `risk.initial_capital` for that strategy's separate account; the sum must be ≤ 1 |

## `config/risk.yaml` (applies to each strategy separately)

| Key | Default | Meaning |
|---|---|---|
| `initial_capital` | 1000 | Virtual USD, split by `capital_fraction` |
| `max_risk_per_trade_pct` | 1 | Loss at stop as % of equity |
| `max_position_usd` | 50 | Max cost of one position |
| `max_simultaneous_positions` | 2 | Open positions per strategy |
| `max_exposure_per_market_usd` | 75 | Per market; must be ≥ `max_position_usd` |
| `max_daily_loss_pct` | 3 | Trips the kill switch and flattens |
| `max_drawdown_pct` | 10 | Trips the kill switch and flattens |
| `max_spread` | 0.04 | No entry above this spread |
| `min_book_liquidity_usd` | 25 | Visible depth within 3 cents |
| `min_expected_net_edge` | 0.02 | Per share, after fees and slippage |
| `max_holding_s` | 240 | Hard cap on any hold |
| `max_feed_staleness_s` | 5 | Base for reference/book staleness checks |
| `min_healthy_exchanges` | 3 | Fresh venues needed to trade |

A tripped kill switch persists across runs. Clear it with `btcpm reset-kill` (or delete
the `kill` entry in `data/state/<strategy>.json` on `paper-state`).

## `config/exchanges.yaml`

Per venue: `enabled`, `symbol`, `quote` (USDT venues are basis-adjusted against USD
venues), `ws_urls` and `rest_urls` (tried in order). `feed_health` sets stale timeout,
reconnect backoff, keepalive interval and dedup cache size.

## Changing settings from the dashboard

The Risk page validates edits and produces YAML. Commit it to `config/risk.yaml`
(the Streamlit app can write it directly when run locally). Workflow inputs override
duration, strategies, data source, dates and research size per run.

## Environment variables

See `.env.example`. None are required. No API keys are used.
