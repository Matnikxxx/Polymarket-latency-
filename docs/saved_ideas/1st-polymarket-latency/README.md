# 1st polymarket latency

Saved 2026-12-28. Paper only. Strategy `pure_latency`: buy a BTC Up/Down outcome when exchange prices move before
Polymarket reprices, sell once it reprices.

- Code as saved: commit `e49418c4c56a9d72472f321eeb5eefecbbdb2a06`. Settings: `settings.yaml` in this folder (a copy).
- Results: [P&L ledger](../../PNL_LEDGER.md). Analysis: [verification status](../../VERIFICATION_STATUS.md).

| Live paper sessions | Best | Realistic | Worst |
|---|---|---|---|
| First 19 (12-15 to 12-23); 17 of 19 positive in the realistic case | +276.84 | +144.93 | −79.67 |
| Last 8 (12-23 to 12-28); 1 of 8 positive in the realistic case | −47.33 | −46.96 | −93.92 |

## Open question

Why it stopped working is not proven. Candidates: thin holiday markets, or Polymarket's December engine and taker-delay
changes letting faster traders take the quotes first. The fill rate began to fall on 12-19, before the holidays.

## Retest plan (2027, after the holidays)

1. Restore the commit and settings above. Check Polymarket's current fees and taker delay first.
2. Run 5 paper sessions of 340 minutes on normal weekdays, 1 % risk, no rule changes.
3. Continue only if the 5 together are positive in the realistic case. Otherwise the edge is gone. Track the fill rate
   (89 % in the good period before 12-18, 41 % at the end) as a diagnostic, not as a pass condition.
4. The `POLYBOLT_WALLET_KEY` secret is not needed: PolyBolt never sent a Chainlink price in any session.
5. Replay the new recordings with `SPEED_TEST`. On the losing sessions 12-25 to 12-28, a 100 ms order delay turned the
   realistic result from −32.27 to +3.90 USD: speed matters, but that is only break-even.
