# Verification status

What was verified against **real live servers** (GitHub Actions, ubuntu-latest runners,
2026-12-13) and what was only tested with deterministic local mocks. Numbers below come
from `paper-state` (`data/state/sessions.jsonl`, `site-data/snapshot.json`,
`data/research/latest_backtest.json`).

## Live runs

| Run | Action | Result |
|---|---|---|
| 12 min session | START | Feeds connected; found RTDS moved, Coinbase gap bug, Polymarket empty-subscription close |
| 4 min session | START | Diagnostics confirmed the causes; fixes verified (0 Coinbase gaps, 0 Polymarket failures) |
| 25 min session | START | Full pipeline: basis anchors, predictions, 7 paper trades, latency stats |
| 30 min session + STOP | START, then STOP | Session stopped gracefully (`stop_requested`) 80 s after start; run concluded `success` |
| recorded backtest | BACKTEST | Replayed 4 recorded sessions, 4.09 M events, 25 s |
| approximate backtest 2026-12-11..12, 15m | BACKTEST (`source=approximate`) | Run succeeded (collection 1 h 43 min, replay 237 s, 2.49 M events) but produced **0 trades**: see below |

## Connections

| Component | Status | Evidence |
|---|---|---|
| Binance WS | **verified live**, via fallback | `stream.binance.com` → HTTP 451 (US geoblock); `data-stream.binance.vision` streamed 183 k messages, 0 parse errors |
| Binance REST | verified live | server time OK (fallback host) |
| Coinbase Advanced Trade WS | **verified live** | 30.9 k messages; heartbeat seq bug found and fixed (0 gaps after fix) |
| OKX WS | **verified live** | port 443 (server notice: 8443 being retired) |
| Bybit WS | **verified live** | 14.4 k messages |
| Bybit REST | **blocked** | `403` from the runner (geoblock); not needed for live trading |
| Kraken WS v2 | **verified live** | 11 k messages |
| Polymarket Gamma discovery | **verified live** | 5 m and 15 m markets found by slug; official `priceToBeat` read |
| Polymarket market WS | **verified live** | 1.25 M messages / 2.48 M book events in 25 min, 0 failures after fix |
| Polymarket REST book / fee-rate | verified live | snapshots used at discovery |
| Chainlink via RTDS | **not available** | server reply: "Price topics moved to PolyBolt" |
| Chainlink via PolyBolt | **auth works, no Chainlink** | unfunded-wallet credentials derived and accepted; `provider: chainlink` request answered with `provider: pyth`, empty snapshot, no updates in 12 min |
| Chainlink reference (reconstructed) | **verified live** | basis anchored on official price-to-beat: 3 anchors, basis −7.2 bps |
| Hourly market (Binance-candle) predictions | partially | needs the session to see the hour's first Binance trade; short sessions started mid-hour had no hourly threshold |
| GitHub Pages deploy | **not available** | repository is private on the free plan; deploy step skipped, artifact produced |

## Measured (small samples — not conclusions)

25-minute live session: 4 BTC moves ≥ 6 bps; Polymarket first reaction n = 7, median
383 ms, P90 898 ms; 80 % reprice n = 3, median 1.56 s. Across the 4 recorded sessions
(replay): 11 moves, Polymarket first reaction n = 17, median 693 ms; 80 % reprice n = 8,
median 2.05 s; edge window n = 4, median 2.3 s. Network delivery (recv − exchange
timestamp) medians 66–88 ms per venue from the runner.

Paper results (live): `pure_latency` 4 trades, −2.82 USD; `latency_momentum` 3 trades,
+0.34 USD. Recorded-replay backtest: `pure_latency` 10 trades, −2.21 USD;
`latency_momentum` 9 trades, −0.04 USD. These samples are far too small for any claim;
no walk-forward out-of-sample verdict exists yet. **Neither strategy is shown to be
profitable.**

Rule change test (same 4 recorded sessions, 4.09 M events): entry price cap 0.90, edge
must clear fees + exit spread + slippage by 0.03, no entries in the last 60 s without a
live Chainlink stream, stop 0.10 with a 5 s grace period.

| Strategy | Before | After |
|---|---|---|
| `pure_latency` | 10 trades, −2.21 USD, win 40 %, fees 2.04 | 5 trades, −2.37 USD, win 20 %, fees 1.26 |
| `latency_momentum` | 9 trades, −0.04 USD, win 56 % | 4 trades, −0.44 USD, win 25 % |

The new rules halved trading and fees but did not improve results. The remaining losses
come from the model's fair value falling within seconds of entry (`edge_gone`,
`momentum_deterioration`), not from stops or expensive entries. These rules were chosen
after looking at this same data, so even a gain here would be in-sample only.

## Paper sessions 2026-12-14 (11.3 h, accounts reset to 500 USD each)

Live paper: `pure_latency` 306 trades, +234.75 USD, win 65 %, fees 134.50;
`latency_momentum` 31 trades, −15.36 USD (hit its 3 % daily loss limit).

Stress replay of the same two recordings (`STRESS_TEST`, net USD, both sessions):

| Order latency | Extra cost per fill | `pure_latency` | `latency_momentum` |
|---|---|---|---|
| 300 ms | 0 | 305 trades, +227.33 | 177 trades, −31.09 |
| 1000 ms | 0 | 260 trades, +208.35 | 152 trades, −31.33 |
| 2000 ms | 0 | 227 trades, +233.54 | 211 trades, −16.94 |
| 300 ms | 0.01 | 47 trades, −31.72 | 38 trades, −33.73 |
| 1000 ms | 0.01 | 43 trades, −31.24 | 35 trades, −31.71 |
| 2000 ms | 0.01 | 123 trades, +25.74 | 37 trades, −30.56 |

The 300 ms replay reproduces the live result, so replay and live agree. The profit
does not depend on order speed, which a true latency edge would. One tick (0.01) worse on
every fill turns it into a loss that trips the 3 % daily loss limit early. Without that
limit, the live trades minus 0.02 per share still net +94 USD (+0.31 per trade).

Interpretation: either Polymarket quotes stay stale for seconds, or the recorded book lags
the real one, so displayed asks overstate what a real order would get. A paper system
cannot tell these apart; only real fills could. **Not shown to be a real edge.**

Fill-reality check (`FILL_CHECK`, the same 306 `pure_latency` paper trades against real
Polymarket trades in the recordings):

* Only 50 % of entries saw any real trade at or below our entry price within 5 s (40 %
  within 2 s); 76 % of exits saw a real trade at or above our exit price within 5 s.
* Unconfirmed entries produced +162.94 USD of the +234.75. Trades with both legs confirmed:
  125 trades, +70.04 USD, win 66 %.
* Our book's lag behind Polymarket's server timestamp: median 0.49 s over all updates, but
  a median of 3.8 s (p90 16 s) for the last update before each entry. Entries happen mostly
  when our view of the book is stale. Caveat: snapshot timestamps may mark the book's last
  change rather than send time, which would inflate this figure.

Conclusion: most of the paper profit came from prices nobody actually traded at, seen
through a lagging book. The confirmed subset is still positive, but it assumes we would
be first in the queue.

### With the stale-book filter (`max_book_lag_s: 1.0`, 2026-12-15)

Entries are now skipped when the last book update lags Polymarket's server time by more
than 1 s. Replay of the same two recordings (stress run 49558754533, numbers taken from
the job logs because a parallel job overwrote the persisted files; fixed in
`persist_state.sh`):

| Order latency | Extra cost per fill | `pure_latency` | `latency_momentum` |
|---|---|---|---|
| 300 ms | 0 | 97 trades, +43.94 | 216 trades, +3.82 |
| 1000 ms | 0 | 61 trades, +17.56 | 102 trades, −27.16 |
| 2000 ms | 0 | 42 trades, +3.51 | 73 trades, −30.76 |
| 300 ms | 0.01 | 95 trades, +2.71 | 59 trades, −30.73 |
| 1000 ms | 0.01 | 61 trades, −7.88 | 42 trades, −32.71 |
| 2000 ms | 0.01 | 42 trades, −17.48 | 36 trades, −32.89 |

Fill check of the 97 filtered `pure_latency` trades (run 49558779928): book lag at entry
median 0.41 s (p90 0.93 s); entries confirmed by a real trade within 5 s 48 %, exits 74 %.
Both legs confirmed: 39 trades, +12.26 USD, win 74 %. Unconfirmed entries: 50 trades,
+33.83 USD.

Now profit falls as order latency rises, which is what a real latency edge looks like.
But the edge is small (+44 USD over 11.3 h on 500 USD, +12 USD on confirmed fills) and
one tick of extra cost per fill removes it. **Still not shown to be a real edge.**

### Recent losses compared with earlier sessions (2026-12-25)

pure_latency live paper trades since 2026-12-15 16:00 UTC. The entry rules did not change; the reversal pause was added
after 2026-12-23 18:07 UTC. "Filled" is the share of retained buy orders that found shares when they arrived.

| Period | Sessions | Trades | Filled | Win | Average loss | Net per trade |
|---|---|---|---|---|---|---|
| 12-15 to 12-18 | 7 | 362 | 87 % | 65 % | −0.74 | +0.31 |
| 12-19 to 12-23 | 12 | 469 | 60 % | 64 % | −1.04 | +0.35 |
| 12-23 to 12-25 (pause on) | 4 | 65 | 36 % | 54 % | −1.85 | −0.40 |

Results fell across most entry prices, both market lengths, all edge sizes and most hours, so a different mix of trades does
not explain it. Resampling whole earlier sessions gave a 4-session best-case total this low in 0 of 20,000 draws (only 19
source sessions; worst-case total: 15 %). The falling fill rate fits quotes being taken or pulled before our order
arrives, leaving worse trades, but the cause is not proven: the last period is small and falls on a holiday.

Possible outside cause (added 2026-12-28, from search summaries; docs.polymarket.com is not reachable from here): Polymarket
launched a new matching engine (NEX) on 2026-12-14 and announced a cut of the crypto taker delay from 150 ms to 100 ms for
2026-12-18, 15:00-16:00 UTC. Our simulated fill rate was 89 % before 12-18, 89 % in the session right after that window, 60 %
from 12-19 to 12-23 and 41 % since. The timing is close but not exact, and profit held until 12-23, so this is a lead, not proof.

### Pause after a reversal exit (`reversal_pause_s`, tested and enabled for `pure_latency` 2026-12-23)

Rule: no new entries for 15 min after a `signal_reversal` exit. Found by dropping trades from the
18 graded live sessions (in-sample): 782 to 477 trades, best +253 to +256 USD, 1c-worse case
-82 to +57 USD. Pauses of 1 to 30 min all improved the 1c-worse case.

Engine replay graded against real trades (`PAUSE_TEST`, run 51357769555; only the four newest full
recordings still existed, and they are part of the same 18 sessions, so this is not out of sample):

| | Trades | Best | Both legs confirmed | 1c worse per fill |
|---|---|---|---|---|
| No pause | 211 | +45.42 | 129 trades, +42.40 | -45.16 |
| 15 min pause | 125 | +53.41 | 78 trades, +40.52 | +0.87 |

The confirmed result is unchanged within noise; the gain is fewer trades and less exposure to worse
fills. In the one choppy session the confirmed result fell from +5.67 to +1.09 USD while the
1c-worse case improved from -44.08 to -13.31 USD.

Out-of-sample replay (run 51677023300, 2026-12-24): the four recorded sessions after the ones used to choose the
pause, each replayed with the pause off and on and graded against real trades (USD, off → on):

| Session | Trades | Best | Realistic | Worst |
|---|---|---|---|---|
| 2026-12-23 (2nd) | 49 → 34 | +25.30 → +28.26 | +9.51 → +12.04 | +3.42 → +13.45 |
| 2026-12-23/24 (quiet) | 5 → 5 | −0.25 → −0.25 | −0.62 → −0.62 | −2.63 → −2.63 |
| 2026-12-24 (quiet) | 10 → 10 | −0.55 → −0.55 | −0.58 → −0.58 | −5.41 → −5.41 |
| 2026-12-24 (2nd) | 54 → 38 | −15.10 → −9.51 | −14.89 → −11.78 | −39.33 → −26.27 |
| Total | 118 → 87 | +9.40 → +17.95 | −6.58 → −0.94 | −43.95 → −20.86 |

Added 2026-12-25 (run 51805122966), stopped by the daily-loss limit with the pause: trades 22 → 12, best −15.28 → −15.07,
realistic −11.88 → −12.20, worst −25.78 → −19.76. The four losing sessions 12-23/24 to 12-25 total best −31.18 → −25.38,
realistic −27.97 → −25.18, worst −73.15 → −54.07, so they lose with the old settings too.

In the table above, the pause reduced losses in both sessions where it changed trades. It did not make the realistic or worst case
profitable. In 2026-12-24 (2nd) without the pause, the 3 % daily-loss limit stopped trading at 15:25 UTC.

## Mock-only (deterministic tests, no network)

WebSocket reconnect after server drop, stale-feed timeout, URL failover, graceful stop
(local mock server); all parsers with sample messages; broker partial fills, latency,
fees, limit expiry, settlement; risk limits and kill switch; backtest ordering and
determinism; walk-forward splitting; dashboard data build; workflow structure.
`pytest`: 56 passed locally and in the `Tests` workflow.

## Approximate (historical) backtest: blocked by Polymarket price history

Collection got 2.37 M Binance trades and klines for Binance, Coinbase, OKX and Kraken.
It also discovered 192 historical 15m markets. However, every CLOB `GET /prices-history`
request for those markets' outcome tokens returned `410 Gone` (384 errors in
`data/historical/coverage_report.json`). With no real Polymarket prices there is nothing
to build the synthetic book from, so every signal ended as `no_book` and neither strategy
traded. The CLI now refuses this case with an explicit error instead of reporting an empty
result. Until Polymarket price history is available again, the only valid backtest is
`source=recorded` (the live recorder captures the real order book).

## Not yet run live

`RESEARCH` (walk-forward) needs many more recorded hours to be meaningful. Run
`PAPER_TRADING` sessions over several days first.

### Buy and hold to settlement (`HOLD_TEST`, run 52376620797, 2026-12-28): rejected

Five recorded sessions (12-25 to 12-28), 443 markets, 1,787 observations at fixed times before expiry. Rule fixed before
any result: buy 25 shares when model probability − ask − entry fee ≥ 0.03, once per market, hold to settlement.

| Measure | Result |
|---|---|
| Brier score (lower is better) | model 0.170, Polymarket mid 0.143; difference +0.027 (95 % CI +0.016 to +0.039, 33 hourly blocks) |
| Bets | 304; average price 0.50, model probability 0.61, actual win rate 0.50 |
| Best / realistic / worst | −93.77 / −60.56 / −168.63 USD (best-case 95 % CI −403 to +222) |

"Realistic" counts entries with a real trade at or below our price within 5 s. Polymarket's price predicts the result better
than our model, and what the model calls an edge is mostly its own error. Limits: holiday period only, and the model has no live
official Chainlink price (PolyBolt sent none in any session), so it works from an estimate.

### Shorter order delay for `pure_latency` (`SPEED_TEST`, run 52378245508, 2026-12-28)

Replay of the five recorded sessions 12-25 to 12-28 with the live rules, graded against real trades (USD):

| Order delay | Trades | Best | Realistic | Worst |
|---|---|---|---|---|
| 300 ms (as live) | 55 | −36.40 | −32.27 | −59.47 |
| 100 ms | 113 | +10.28 | +3.90 | −32.87 |
| 0 ms (unreachable) | 203 | +23.92 | −1.96 | −43.00 |

Faster orders removed most of the loss, but the realistic case is only about break-even. Polymarket reportedly holds crypto
taker orders for about 100 ms, so 100 ms in total is close to the best possible. Limits: five holiday sessions; market data
arrives as late as it did on the GitHub runner, so the benefit of receiving prices sooner is not measured.

### Slow markets, buy and hold (`SLOW_TEST`, 2026-12-28): rejected at real trading costs

Yes/No markets listed at least 7 days, sports games excluded, scheduled end 2025-01 to 2026-12, decisions on Mondays only,
one 10 USD bet per market. Primary rule, fixed in advance: buy No when Yes costs 0.05-0.20.

| Run | Bets | Result (USD) |
|---|---|---|
| 1 (52387282905), final volume >= 50,000 | 7,768 | realistic -2,625: biased, because upsets attract volume |
| 2 (52388378350), a quarter of events, final volume >= 1,000 | 7,553 | best +1,433, realistic +1,147 (95 % CI +576 to +1,723), worst +316 |
| 2 with buying cost measured on live books | 7,553 | **-740 (95 % CI -1,241 to -231)** |

"Realistic" assumed a cost of 1 cent. On 406 open markets that match the rule, filling 10 USD cost 3.2 cents on average
(median 2.1) above the history price; break-even is just under 2 cents. Betting only where the cost was low did not help (-0.3 %).
The secondary rule (favourites) earned +1,024 at 1 cent and has the same cost problem. `fade_yes` lost -3,355.
Limits: run 2 was designed after seeing run 1; live costs were measured on one evening; final volume is not known in advance.

### Other ideas, one live scan on 2026-12-28

- Buying every outcome of an event below 1 USD: 2,011 multi-outcome events (scan stopped at 8,000 events). Four fixed-list
  events showed an edge after fees, at most 0.5 cents per set and mostly months from settlement. Other hits had incomplete
  outcome lists, so they are not arbitrage. Buying every No: none.
- Liquidity rewards: about 82,000 USD per day configured across 7,623 paying markets (first 20,000 listed), median 3 USD per day,
  usual minimum 20 shares. Some books had almost no competing orders. Earnings are **not tested**: fills against us are the risk.

### Posting prices for liquidity rewards (`MAKER_TEST`, run 52394373797, 2026-12-28 21:59 to 2026-12-29 03:39 UTC)

Paper only: 20 markets, minimum-size quotes at half the reward band, refreshed every minute, filled only by real public trades.
No reward was really paid; the reward is an estimate from Polymarket's published formula.

| Case | USD in 5.65 h |
|---|---|
| Best | +107.90 |
| Realistic | +101.87 (rewards 119.16, trading -17.29) |
| Worst | +37.41 |

The simulation cannot attract rivals, but real rivals arrived anyway: our average reward share per hour was
82, 70, 61, 35, 20 and 14 %, and minutes without any rival fell from 79 % to 2 %. The rewards must stay above 14.5 % of the
estimate to cover the trading loss. With 1, 4, 6 and 9 extra identical rivals per market the result is +44, +10, +3 and -2 USD.
Only 61 real trades happened, two pools dropped to zero, and peak capital was about 607 USD. One evening is not evidence of profit.

#### Session 2, hourly re-picking (run 52480563035, 2026-12-29 08:21 to 14:00 UTC)

| Version (USD in 5.65 h) | Best | Realistic | Worst | Rewards (estimate) | Trading | Peak capital |
|---|---|---|---|---|---|---|
| Switch: re-pick 20 markets every hour (primary) | +171.37 | +136.66 | +48.51 | 158.05 | -21.39 | 660 |
| Stay: keep the first 20 | +103.71 | +94.64 | +37.60 | 102.93 | -8.29 | 801 |

Average reward share by hour: switch 82, 62, 64, 52, 53, 54 %; stay 82, 50, 37, 37, 15, 8 %. All six picks happened; 7 to 16 of 20
markets changed each time. The early profit and the crowding both repeated. With 1, 2, 4, 6 and 9 extra identical rivals per market:
switch +61, +35, +14, +4.5, -3; stay +45, +29, +15, +9, +4. Switching therefore helps only while competition is light.
Break-even reward share: switch 13.5 % of the estimate, stay 8.1 %. 574 real trades; no market vanished.
Still unproven: that Polymarket would pay the estimate, how rivals react to our own orders, and losses from sudden news.

#### Do real reward earners make money? (public data, 2026-12-29)

Reward payments are public (`/v2/activity?type=REWARD`, `/v2/user-pnl`) and really are paid daily. Cohort: 6,611 wallets that
traded in 500 reward markets from 11-30 to 12-06; the 1,260 that earned at least 14 USD in rewards from 11-23 to 12-06 were followed
afterwards, from 12-07 to the 12-29 00:00 UTC point (22 days). All-in = trading, open positions, rewards, rebates and yield.

| Group (chosen before the test period) | Wallets | Made money | Median all-in | Median rewards | Median trading |
|---|---|---|---|---|---|
| All | 1,260 | 54 % | +17 | 59 | -53 |
| Mainly farmers, 1-5 USD/day | 211 | 49 % | 0 | 25 | -18 |
| Mainly farmers, 5-20 USD/day | 127 | 40 % | -3 | 89 | -90 |
| Mainly farmers, 20+ USD/day | 212 | 65 % | +241 | 1,028 | -687 |

"Mainly farmers" means rewards of at least 1 % of traded volume. Together the 550 farmers lost 56 % of their rewards through
trading; our two paper sessions lost only 14 to 15 %, so the simulation is probably too optimistic. Limits: capital per wallet is
unknown, wallets may trade for other reasons too, and the markets came from the list that still paid rewards on 12-29.

#### Session 3 (run 52567910532, 2026-12-29 16:51 to 22:30 UTC)

Switch (primary): best +157.86, simulated +130.07, worst +38.35 USD; rewards 171.31 (estimate), trading -41.24, peak capital 555.
Stay: +44.72 / +34.40 / +5.56. Reward share by hour, switch: 50, 44, 59, 62, 51, 67 %; stay: 50, 23, 25, 29, 28, 30 %.
Extra identical rivals 1, 2, 4, 6, 9: switch +48.5, +20.7, -2.3, -12.4, -20.3. The trading loss was 24 % of the estimated rewards
(sessions 1 and 2: 15 % and 14 %).

Running total (session 1 stay, sessions 2 and 3 switch). The last two columns are estimates: they replace the simulated trading loss
by 56 % and 130 % of rewards, the losses of all real reward farmers and of those earning 5-20 USD per day.

| Session | Good (simulated) | More realistic | Bad |
|---|---|---|---|
| 1 | +101.87 | +52.43 | -35.75 |
| 2 | +136.66 | +69.54 | -47.42 |
| 3 | +130.07 | +75.38 | -51.39 |
| Total | +368.60 | +197.35 | -134.56 |

#### Session 4, check session 1 of 5 (run 52631233599, 2026-12-29 22:52 to 2026-12-30 04:31 UTC)

Rules unchanged. Drop the idea if, over the five check sessions, trading losses exceed half of the rewards in total, or two or more
sessions lose money in the simulation.

Switch (primary): best +187.28, simulated +169.77, worst +81.64 USD; rewards 164.80 (estimate), trading +4.97, peak capital 560.
Stay: +70.00 / +34.48 / -20.16, trading -65.61, which is 66 % of its rewards. Reward share by hour, switch: 65, 63, 66, 70, 69, 69 %;
stay: 65, 53, 42, 25, 37, 44 %. Extra identical rivals 1, 2, 4, 6, 9: switch +90, +63, +41, +31, +24. The two best trades of the switch
version (+15.35 together) explain its positive trading result.

More realistic +72.51, bad -49.44. Running total of four sessions: good +538.37, more realistic +269.86, bad -184.00;
trading loss 12 % of 613.32 estimated rewards.

Reporting balance (user's choice, 2026-12-30): starts at 1,000 USD. After session 4: good 1,538.37, more realistic 1,269.86, bad 816.00.

#### Session 5, check session 2 of 5 (run 52730350076, 2026-12-30 10:25 to 16:05 UTC)

Switch (primary): best +96.40, simulated +85.57, worst +26.47 USD; rewards 103.67 (estimate, lowest of the switch sessions), trading
-18.09 (17 % of rewards), peak capital 567. Stay: +53.53 / +46.01 / +16.75, trading +0.54, so the smaller trading loss of switching in
session 4 did not repeat. Reward share by hour, switch: 57, 56, 63, 71, 24, 63 %; stay: 57, 30, 27, 20, 15, 13 %.
Extra identical rivals 1, 2, 4, 6, 9: switch +37, +20, +6, 0, -5.

More realistic +45.61, bad -31.10. Balances after five sessions from 1,000: good 1,623.94, more realistic 1,315.47, bad 784.90.
Check sessions 4 and 5 together: trading loss 13.12 of 268.47 rewards (5 %), no losing session.

#### Session 6, extra (run 52799656806, 2026-12-30 17:13 to 22:52 UTC)

Declared before the start as an extra session: it counts in the balance, not toward the five check sessions.

Switch (primary): best +138.45, simulated +105.48, worst +15.80 USD; rewards 155.53 (estimate), trading -50.06 (32 % of rewards, the
highest so far), peak capital 777 (also the highest). Stay: +78.73 / +69.09 / +17.99, trading -21.34. Reward share by hour, switch:
63, 68, 65, 63, 58, 57 %; stay: 63, 57, 44, 40, 32, 34 %. Extra identical rivals 1, 2, 4, 6, 9: switch +31, +6, -15, -24, -31.
The two US-afternoon sessions (3 and 6) had the largest trading losses: 24 % and 32 %, against -3 % to 17 % in the other four.

More realistic +68.43, bad -46.66. Balances after six sessions from 1,000: good 1,729.42, more realistic 1,383.90, bad 738.24;
trading loss 143.10 of 872.52 estimated rewards (16 %).

#### Session 7, extra (run 52863985392, 2026-12-30 23:42 to 2026-12-31 05:21 UTC)

Declared before the start as an extra session: it counts in the balance, not toward the five check sessions.

Switch (primary): best +90.14, simulated +60.45, worst -4.77 USD (first negative worst case); rewards 98.34 (estimate, the lowest so
far), trading -37.89 (39 % of rewards, the highest so far), peak capital 800. One earthquake market caused -23.47 of the trading loss
in two hours, with 105 shares held. Stay: +66.08 / +44.86 / +1.72, trading -10.80, peak capital 954. Reward share by hour, switch:
62, 40, 49, 58, 50, 52 %; stay: 62, 41, 44, 46, 40, 35 %. Extra identical rivals 1, 2, 4, 6, 9: switch +16, 0, -13, -19, -24.

More realistic +43.27, bad -29.50. Balances after seven sessions from 1,000: good 1,789.87, more realistic 1,427.17, bad 708.74;
trading loss 180.99 of 970.86 estimated rewards (19 %). Trading loss by session: 15, 14, 24, -3, 17, 32, 39 % of rewards.
