"""Settlement prediction for one market.

Inputs are labelled by provenance:
  threshold ("price to beat"): official (Gamma) | reconstructed (reference observation at
  window start) | missing.
  current reference: official (latest Chainlink value, if fresh) and the estimated
  nowcast (composite exchange price x Chainlink basis). The nowcast is what lets a faster
  exchange signal anticipate the next Chainlink value.
For markets whose rules name Binance (hourly), the reference is the Binance BTCUSDT
price and the threshold is the hour's opening price.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from ..chainlink.twap import ReferenceState, step_integral
from ..polymarket.market_discovery import Market
from .probability_model import prob_at_or_above, settlement_moments


@dataclass
class Prediction:
    slug: str
    p_up: float
    p_down: float
    expected_settlement: float
    threshold: float
    threshold_type: str
    reference_now: float
    reference_type: str          # official | estimated
    required_move: float         # threshold - expected reference now (USD)
    required_move_bps: float
    tau: float
    std: float

    def to_dict(self) -> dict:
        return asdict(self)


class SettlementPredictor:
    def __init__(self, tail_df: float = 5.0, chainlink_fresh_s: float = 10.0, threshold_sd_bps: float = 3.0) -> None:
        self.tail_df = tail_df
        self.fresh = chainlink_fresh_s
        # error of an estimated open (basis drift between anchors: about 2-3 bps live)
        self.threshold_sd_bps = threshold_sd_bps

    def resolve_threshold(self, m: Market, ref: ReferenceState | None, binance_open: float | None,
                          composite_open: float | None = None) -> None:
        if m.price_to_beat is not None:
            return
        if m.resolution_source == "binance":
            if binance_open:
                m.price_to_beat, m.price_to_beat_type = binance_open, "reconstructed"
        elif ref is not None:
            v = ref.value_at(m.start_ts, tolerance=5.0) or ref.first_at_or_after(m.start_ts, tolerance=2.0)
            if not v:
                # Gamma publishes priceToBeat minutes late: estimate it as composite at open x exp(basis)
                v = ref.nowcast(composite_open)
            if v:
                m.price_to_beat, m.price_to_beat_type = v, "reconstructed"

    def predict(self, m: Market, now: float, ref: ReferenceState | None, composite: float | None,
                sigma_ret_per_sqrt_s: float, drift_ret_per_s: float = 0.0, binance_mid: float | None = None,
                binance_open: float | None = None, composite_open: float | None = None) -> Prediction | None:
        self.resolve_threshold(m, ref, binance_open, composite_open)
        if m.price_to_beat is None:
            return None
        tau = m.end_ts - now
        if m.resolution_source == "binance":
            if not binance_mid:
                return None
            spot, rtype = binance_mid, "estimated"
            obs = 0.0
            window = 0.0
        else:
            if ref is None or (ref.last() is None and ref.basis_n == 0):
                return None
            last_ts, last_v, _ = ref.last() or (-1e18, None, None)
            nc = ref.nowcast(composite)
            if nc is not None:
                spot, rtype = nc, ("estimated" if ref.last() else "reconstructed")
            elif now - last_ts <= self.fresh:
                spot, rtype = last_v, "official"
            else:
                return None
            window = m.twap_seconds
            obs = 0.0
            if window > 0 and tau < window:
                obs, cov = step_integral(ref.ts, ref.vs, m.end_ts - window, now)
                # uncovered observed time: fill with the latest value (labelled estimated)
                obs += spot * max(0.0, (window - tau) - cov)
        sigma = sigma_ret_per_sqrt_s * spot
        mean, std = settlement_moments(spot, sigma, max(tau, 0.0), window, drift_ret_per_s * spot, obs)
        if m.price_to_beat_type == "reconstructed" and m.resolution_source != "binance":
            std = math.hypot(std, 1e-4 * self.threshold_sd_bps * spot)   # threshold itself uncertain
        p_up = prob_at_or_above(mean, std, m.price_to_beat, self.tail_df)   # ties resolve Up
        req = m.price_to_beat - spot
        return Prediction(m.slug, p_up, 1 - p_up, mean, m.price_to_beat, m.price_to_beat_type, spot, rtype,
                          req, 1e4 * req / spot, tau, std)


def required_bps(pred: Prediction) -> float:
    return pred.required_move_bps if math.isfinite(pred.required_move_bps) else 0.0
