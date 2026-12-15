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

Note 2026-12-15: entries confirmed by a real trade (21) lost 3.00 USD, win 38 %; unconfirmed
entries (31) made +18.66 USD, win 90 %. The paper wins come mostly from prices nobody traded at.
