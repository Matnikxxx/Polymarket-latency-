"""Position sizing for binary outcome shares.

Worst-case loss per share is bounded by the entry price (shares can go to 0). Stops are
not guaranteed in thin books, so the per-share risk used for sizing is
min(price, stop_loss * gap_multiplier).
shares = min(risk_budget / risk_per_share, max_position_usd / price,
             depth_fraction * executable_depth_shares, available_cash / all-in price)
"""
from __future__ import annotations

import math


def size_shares(equity: float, price: float, risk_pct: float, max_position_usd: float, stop_loss: float,
                available_cash: float, depth_shares: float, fee_per_share: float = 0.0,
                gap_multiplier: float = 2.0, depth_fraction: float = 0.5, min_shares: float = 5.0,
                remaining_market_capacity_usd: float = math.inf) -> float:
    if price <= 0 or price >= 1 or equity <= 0:
        return 0.0
    risk_per_share = min(price, stop_loss * gap_multiplier) + fee_per_share
    n = min(
        equity * risk_pct / 100 / risk_per_share,
        max_position_usd / price,
        remaining_market_capacity_usd / price,
        depth_fraction * depth_shares,
        available_cash / (price + fee_per_share),
    )
    n = math.floor(max(n, 0.0) * 100) / 100      # Polymarket share sizes: 2 decimals
    return n if n >= min_shares else 0.0
