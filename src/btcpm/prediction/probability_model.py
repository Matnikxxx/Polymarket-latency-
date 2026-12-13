"""Settlement-value distribution under an arithmetic Brownian motion with drift.

Let S_t be the current (nowcast) reference, sigma the price volatility in USD/sqrt(s),
mu the drift in USD/s, tau = T - t the time to expiry and W the averaging window
(W = 0: point price at T).

Case tau >= W:  A = (1/W) * integral_{T-W}^{T} S_u du
                E[A] = S_t + mu*(tau - W/2),     Var[A] = sigma^2 * (tau - W + W/3)
Case tau < W :  part of the window is already observed (I_obs over length W - tau)
                A = (I_obs + integral_t^T S_u du) / W
                E[A] = (I_obs + S_t*tau + mu*tau^2/2) / W,   Var[A] = sigma^2 * tau^3 / (3 W^2)
W = 0        :  E = S_t + mu*tau, Var = sigma^2 * tau

P(Up) = P(A >= K). Tails use a Student-t with `df` degrees of freedom scaled to the same
variance (df = inf -> Gaussian); fat tails keep extreme probabilities conservative.
"""
from __future__ import annotations

import math

from scipy import stats


def settlement_moments(spot: float, sigma: float, tau: float, window: float = 0.0, drift: float = 0.0,
                       observed_integral: float = 0.0) -> tuple[float, float]:
    tau = max(tau, 0.0)
    if window <= 0:
        return spot + drift * tau, sigma * math.sqrt(tau)
    if tau >= window:
        return spot + drift * (tau - window / 2), sigma * math.sqrt(tau - window + window / 3)
    mean = (observed_integral + spot * tau + drift * tau * tau / 2) / window
    return mean, sigma * math.sqrt(tau ** 3 / 3) / window


def prob_at_or_above(mean: float, std: float, threshold: float, df: float = 5.0) -> float:
    if std <= 1e-12:
        return 1.0 if mean >= threshold else 0.0
    z = (threshold - mean) / std
    if not math.isfinite(df) or df > 200:
        return float(stats.norm.sf(z))
    scale = math.sqrt((df - 2) / df) if df > 2 else 1.0     # unit-variance t
    return float(stats.t.sf(z / scale, df))
