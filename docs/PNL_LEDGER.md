# Paper P&L ledger (`pure_latency`, three cases)

Running balance on a notional 500 USD, updated after each paper session. Paper only: no
real orders. Cases per session:

* **Best**: paper net profit, every order fills at the displayed price.
* **Realistic**: only trades where real Polymarket trades confirm both legs within 5 s
  (`FILL_CHECK`, `pnl_both_legs_confirmed_5s`).
* **Worst**: paper net minus 0.01 USD per share on every taker fill (chasing the price
  by one tick).

| Session | Trades | Best | Realistic | Worst | Balance best / realistic / worst |
|---|---|---|---|---|---|
| Start | | | | | 500.00 / 500.00 / 500.00 |
| 2026-12-14 replay with stale-book filter (11.3 h) | 97 | +43.94 | +12.26 | +2.71 | 543.94 / 512.26 / 502.71 |
| 2026-12-15 live paper (340 + 40 min) | 52 | +15.66 | −3.36 | −5.75 | 559.60 / 508.90 / 496.96 |
| 2026-12-16 live paper (340 min) | 33 | +10.40 | +3.95 | −4.39 | 570.00 / 512.85 / 492.57 |
| 2026-12-16/17 live paper (340 min) | 35 | +12.62 | +5.64 | −1.07 | 582.62 / 518.49 / 491.50 |
| 2026-12-17 live paper (340 min) | 48 | +10.76 | +13.86 | −11.27 | 593.38 / 532.35 / 480.23 |
| 2026-12-17/18 live paper (340 min) | 51 | +31.27 | +9.30 | +10.19 | 624.65 / 541.65 / 490.42 |
| 2026-12-18 live paper (340 min) | 111 | +17.51 | +3.67 | −31.95 | 642.16 / 545.32 / 458.47 |
| 2026-12-18/19 live paper (340 min) | 32 | +13.57 | +11.98 | −0.69 | 655.73 / 557.30 / 457.78 |
| 2026-12-19 live paper (340 min, quiet Saturday) | 8 | +4.52 | +2.80 | +1.30 | 660.25 / 560.10 / 459.08 |
| 2026-12-19 live paper (340 min, quiet Saturday) | 14 | +5.95 | +5.29 | +0.76 | 666.20 / 565.39 / 459.84 |
| 2026-12-19/20 live paper (340 min) | 28 | +46.39 | +39.52 | +34.95 | 712.59 / 604.91 / 494.79 |
| 2026-12-20 live paper (340 min, choppy) | 78 | −2.38 | +0.64 | −35.13 | 710.21 / 605.55 / 459.66 |
| 2026-12-20/21 live paper (340 min) | 33 | −5.34 | −11.17 | −19.21 | 704.87 / 594.38 / 440.45 |
| 2026-12-21 live paper (340 min, state saved to 14:31 only) | 20 | +28.41 | +13.31 | +19.42 | 733.28 / 607.69 / 459.87 |
| 2026-12-21 live paper (340 min) | 31 | +21.00 | +3.55 | +8.17 | 754.28 / 611.24 / 468.04 |
| 2026-12-21/22 live paper (340 min) | 21 | +12.87 | +6.00 | +4.19 | 767.15 / 617.24 / 472.23 |
| 2026-12-22 live paper (340 min) | 48 | +26.67 | +20.68 | +6.30 | 793.82 / 637.92 / 478.53 |
| 2026-12-22/23 live paper (340 min, choppy) | 99 | −2.35 | +4.62 | −45.96 | 791.47 / 642.54 / 432.57 |
| 2026-12-23 live paper (340 min) | 40 | +5.46 | +6.55 | −11.50 | 796.93 / 649.09 / 421.07 |
| 2026-12-23 (2nd) live paper (340 min) | 49 | +23.85 | +8.10 | +1.97 | 820.78 / 657.19 / 423.04 |
| 2026-12-23/24 live paper (340 min, pause on, quiet) | 5 | −0.25 | −0.62 | −2.63 | 820.53 / 656.57 / 420.41 |
| 2026-12-24 live paper (340 min, pause on, quiet) | 10 | −0.55 | −0.58 | −5.41 | 819.98 / 655.99 / 415.00 |
| 2026-12-24 (2nd) live paper (340 min, pause on) | 39 | −9.83 | −11.77 | −26.58 | 810.15 / 644.22 / 388.42 |
| 2026-12-25 live paper (340 min, pause on, stopped 09:16 UTC) | 11 | −15.37 | −13.92 | −19.60 | 794.78 / 630.30 / 368.82 |
| 2026-12-25/26 live paper (340 min, pause on, quiet, check 1 of 5) | 10 | −0.24 | +0.79 | −4.34 | 794.54 / 631.09 / 364.48 |
| 2026-12-26 live paper (340 min, pause on, quiet, check 2 of 5) | 7 | −1.15 | −0.27 | −4.55 | 793.39 / 630.82 / 359.93 |
| 2026-12-26 (2nd) live paper (340 min, pause on, quiet, check 3 of 5) | 10 | −4.87 | −4.60 | −9.23 | 788.52 / 626.22 / 350.70 |
| 2026-12-28 live paper (340 min, pause on, stopped 15:31 UTC, check 4 of 5) | 16 | −15.07 | −15.99 | −21.58 | 773.45 / 610.23 / 329.12 |

Note 2026-12-15: entries confirmed by a real trade (21) lost 3.00 USD, win 38 %; unconfirmed
entries (31) made +18.66 USD, win 90 %. The paper wins come mostly from prices nobody traded at.

Note 2026-12-16: this time confirmed entries (19) made +7.88 USD, win 74 %; unconfirmed (14)
+2.51 USD. Better than 2026-12-15, but one session is a small sample.

Note 2026-12-17: confirmed entries (20) +2.18 USD, win 55 %; unconfirmed (15) +10.44 USD, win 87 %.

Note 2026-12-17 (2nd): realistic beat best: the 17 trades with both legs confirmed made +13.86 USD
(win 76 %); the other 31 lost 3.10 USD. Worst case large because ~1,100 shares were traded.

Note 2026-12-18: confirmed entries (25) +7.92 USD, win 72 %; unconfirmed (26) +23.35 USD, win 88 %.

Note 2026-12-18 (2nd): choppy session, 51 of 111 exits were signal reversals. Confirmed entries (56)
+0.82 USD, win 52 %; unconfirmed (55) +16.69 USD.

Note 2026-12-19: 69 % of entries confirmed (best so far). Both legs confirmed: 16 trades +11.98 USD.
Worst case charges one leg for trades held to official resolution (no exit fill).

Note 2026-12-19 (2nd): quiet market, only 8 trades, all winners. Feeds ran the full session.

Note 2026-12-19 (3rd): 71 % of entries confirmed; both legs confirmed 9 trades +5.29 USD, win 89 %.

Note 2026-12-20: best session so far. Both legs confirmed 16 trades +39.52 USD, win 94 %. Top three trades
(+15.55 USD) bought cheap tokens (0.008-0.55) that repriced fast; profit is concentrated.

Note 2026-12-20 (2nd): choppy, 41 of 78 exits were signal reversals. Confirmed entries (46) −5.35 USD,
win 43 %. Pattern so far: sessions with many signal-reversal exits earn little and bleed in the worst case.

Note 2026-12-21: losing session. Confirmed entries (26) −10.85 USD, win 42 %; unconfirmed (7) +5.51 USD.

Note 2026-12-21 (2nd): the final save failed (fixed in persist_state.sh); trades after 14:31 UTC are
missing. Both legs confirmed 9 trades +13.31 USD, win 89 %.

Note 2026-12-21 (3rd): confirmed entries (17) +3.55 USD, win 71 %; unconfirmed (14) +17.45 USD, win 93 %.

Note 2026-12-22: 76 % of entries confirmed; both legs confirmed 12 trades +6.00 USD, win 83 %.

Note 2026-12-22 (2nd): 75 % of entries confirmed; both legs confirmed 29 trades +20.68 USD, win 72 %.

Note 2026-12-23: choppy, 40 of 99 exits were signal reversals. Third such session (111, 78, 99 trades):
all near zero in best/realistic and the three largest worst-case losses (−31.95, −35.13, −45.96).

Note 2026-12-23 (2nd): both legs confirmed 22 trades +6.55 USD, win 73 %.

Note 2026-12-23 (last session without the pause): 78 % of entries confirmed; both legs confirmed 32 trades +8.10 USD, win 78 %.
The 11 unconfirmed entries made +20.00 USD, most of the best-case profit.

**Rule change:** every session up to and including "2026-12-23 (2nd)" ran without the reversal pause.
Later rows run with `reversal_pause_s: 900` on pure_latency (first one: run 51405406129). Compare them separately.

Note 2026-12-23/24: first session with the pause, but no reversal exits, so the pause never triggered. Quiet market:
4.7 M price ticks against 9.2 M the session before. All 5 entries confirmed; both legs confirmed 4 trades −0.62 USD.

Note 2026-12-24: quiet again (5.4 M price ticks). Both legs confirmed 8 trades −0.58 USD, win 75 %; two stop losses
(−6.25 USD) erased the wins. The pause triggered once, at 08:31 UTC, and covered the rest of the session (about 14 min).

Note 2026-12-24 (2nd): busy market (11.4 M price ticks), largest realistic loss so far. Confirmed entries (28) −12.88 USD,
win 50 %. The pause triggered 8 times; 11 reversal exits still cost 14.01 USD and 4 edge-gone exits 10.20 USD.
Pause sessions so far (3, 54 trades): best −10.62, realistic −12.97, worst −34.63 USD. A later
replay of the same recording without the pause lost more (−15.10 / −14.89 / −39.33); see VERIFICATION_STATUS.md.

Note 2026-12-25: the 3 % daily-loss limit stopped trading at 09:16 UTC, 3 h 10 min into the session. Largest best-case and
realistic loss so far; both legs confirmed 9 trades −13.92 USD, win 22 %. The pause triggered twice.
Pause sessions so far (4, 65 trades): best −25.99, realistic −26.89, worst −54.23 USD. All four lost in every case.

Note 2026-12-25/26: first of five check sessions with unchanged rules. Proposed stop rule: if the five together lose in the
realistic case and the fill rate stays under 50 %, stop the strategy. This session: 9 of 29 buy orders filled (31 %), all 10
entries confirmed, both legs confirmed 7 trades +0.79 USD. Quiet market (4.1 M price ticks); the pause triggered 3 times.

Note 2026-12-26: check 2 of 5. 7 of 12 buy orders filled (58 %), all 7 entries confirmed, both legs confirmed 6 trades
−0.27 USD. One edge-gone exit (−4.01 USD) outweighed five wins (+3.73 USD). Quietest pause session (3.4 M price ticks);
no reversal exits. Checks so far (2): realistic +0.52 USD, 16 of 41 orders filled (39 %).

Note 2026-12-26 (2nd): check 3 of 5. 9 of 13 buy orders filled (69 %); both legs confirmed 7 trades −4.60 USD, win 43 %.
Quietest pause session (2.9 M price ticks); the pause triggered twice. Checks so far (3): realistic −4.08 USD, 25 of 54
orders filled (46 %).

Note 2026-12-28: check 4 of 5, a Monday. The 3 % daily-loss limit stopped trading at 15:31 UTC. Largest realistic loss so far;
15 of 16 entries confirmed, both legs confirmed 14 trades −15.99 USD, win 21 %. 14 of 25 buy orders filled (56 %).
Checks so far (4): realistic −20.07 USD, 39 of 79 orders filled (49 %). All pause sessions (8, 108 trades): best −47.32,
realistic −46.96, worst −93.93 USD.

**Final (2026-12-28):** stopped after check 4 of 5. Check 5 needed more than +20.07 USD realistic to pass; 2 of 27 live
sessions reached that. Final balances: best 773.45, realistic 610.23, worst 329.12 (from a notional 500).
