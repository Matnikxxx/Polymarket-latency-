# Latency research

Goal: measure, with real data only, how long Polymarket BTC Up/Down books take to react
to BTC moves on five exchanges and on Chainlink, and whether that window is long enough
to trade after costs. **No latency number in this project is assumed or invented.**
Numbers appear only after a live session or a replay of recorded live data.

## Timestamps

Every event carries:

- `recv_ts`: local wall-clock time when this machine received the message.
- `exch_ts`: the venue's own event timestamp, when the venue sends one (Binance `T`/`E`,
  Coinbase `event_time`/`time`, OKX `ts`, Bybit `T`/`ts`, Kraken `timestamp`,
  Polymarket `timestamp`, Chainlink `timestamp`).

Two kinds of lag are reported **separately and never mixed**:

| Lag | Meaning | Caveat |
|---|---|---|
| receipt lag (`recv_lag`) | difference of `recv_ts`: what this machine could act on | includes network distance to each venue |
| exchange lag (`exch_lag`) | difference of `exch_ts`: approximate price discovery | includes clock offsets between venues |

Network delivery delay per venue = `recv_ts − exch_ts` (needs a synchronised clock).
The clock monitor probes each venue's REST server time every few minutes and reports
the offset (NTP-style midpoint) so delivery numbers can be judged.

## Move events (`latency/latency_monitor.py`)

A move opens when one venue's mid return over `move_lookback_s` (2 s) crosses
`move_threshold_bps` (6 bps), with no open move in that direction and a 3 s cooldown.
The thresholds are the move-detection parameters of the first configured strategy, so
latency is measured on the same moves the strategies trade. For the next 15 s the
monitor records:

- each other venue: first time its return crosses `confirm_threshold_bps` (3 bps) the same way (receipt and
  exchange lag);
- Chainlink: first update after the move, and first update in the move direction;
- each live Polymarket market:
  - `first_reaction_lag`: first Up mid change ≥ half a tick in the move direction;
  - `reprice80_lag`: Up mid has covered 80 % of the gap to the model fair value at detection;
  - `opportunity_window`: how long the executable edge (fair − ask − costs) stayed positive;
    `None` means still open at the horizon;
- momentum features at detection and the composite return over the 15 s horizon, signed by direction (`post_ret_bps`).

## Statistics (`latency/latency_statistics.py`)

For every lag: count, mean, median, P75, P90, P95, P99, max. Grouped by leader
exchange, by market duration (5 m/15 m/1 h), by UTC hour and by volatility regime
(low/normal/high from the EWMA vol). Lead-lag between venues is also estimated by
cross-correlation of 100 ms returns (`lead_lag_matrix`, `research/statistical_analysis.py`).

## Research questions and where they are answered

| Question | Output |
|---|---|
| Which exchange moves first most often? | `leader_counts` in the latency report |
| How long until other venues follow? | `exchange_reaction_recv`, `exchange_reaction_exch` |
| How long is Chainlink behind exchanges? | `chainlink_first_update`, `chainlink_same_dir` (empty while no Chainlink stream is available; see API_DOCUMENTATION.md) |
| How long is Polymarket behind exchanges? | `polymarket_first_reaction`, `polymarket_reprice80` |
| Is the window longer than our order latency? | `opportunity_window` vs `paper.order_latency_ms` |
| Does it depend on market duration, hour, volatility? | `pm_reaction_by_*` |
| Network delivery per venue | `delivery_latency` (recv − exch), with clock offsets |
| Lead-lag structure | `lead_lag` matrix (research report) |
| Do moves continue (for strategy 2)? | `post_ret_bps` vs momentum score |

## Where to see it

Dashboard pages **Feeds** (delivery, health, clock) and **Latency** (distributions,
breakdowns, lead-lag). The latest 50 raw move records are in the live snapshot (`recent`); the
full latency report of the last session is in `data/state/live_snapshot.json` (persisted to `paper-state`). Replays of recordings (`btcpm backtest`, `btcpm research`) recompute it over all recorded sessions.

## Honesty rules in code

- Lags with missing timestamps are left out, not filled.
- A Polymarket reaction is counted only on a real book change after the move.
- Exchange-time lags are labelled approximate because of clock offsets.
- GitHub-hosted runners are in US/EU data centres, far from some venues. Measured
  receipt lags describe that location, not a co-located trader.
