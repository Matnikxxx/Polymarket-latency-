"""Typed configuration loaded from config/*.yaml (pydantic-validated)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator


class ExchangeCfg(BaseModel):
    enabled: bool = True
    symbol: str
    quote: str
    ws_urls: list[str]
    rest_urls: list[str]


class FeedHealthCfg(BaseModel):
    stale_after_s: float = Field(10.0, gt=0)
    reconnect_base_s: float = Field(1.0, gt=0)
    reconnect_max_s: float = Field(30.0, gt=0)
    app_ping_interval_s: float = Field(15.0, gt=0)
    dedup_cache: int = Field(20000, gt=100)


class RiskCfg(BaseModel):
    initial_capital: float = Field(1000.0, gt=0)
    max_risk_per_trade_pct: float = Field(1.0, gt=0, le=100)
    max_position_usd: float = Field(50.0, gt=0)
    max_simultaneous_positions: int = Field(2, ge=1, le=50)
    max_exposure_per_market_usd: float = Field(75.0, gt=0)
    max_daily_loss_pct: float = Field(3.0, gt=0, le=100)
    max_drawdown_pct: float = Field(10.0, gt=0, le=100)
    max_spread: float = Field(0.04, gt=0, lt=1)
    min_book_liquidity_usd: float = Field(25.0, ge=0)
    min_expected_net_edge: float = Field(0.02, ge=0, lt=1)
    max_holding_s: float = Field(240, gt=0)
    max_feed_staleness_s: float = Field(5.0, gt=0)
    min_healthy_exchanges: int = Field(3, ge=1, le=5)

    @model_validator(mode="after")
    def _check(self) -> "RiskCfg":
        if self.max_exposure_per_market_usd < self.max_position_usd:
            raise ValueError("max_exposure_per_market_usd must be >= max_position_usd")
        return self


class FeeCfg(BaseModel):
    rate: float = Field(ge=0, le=1)
    exponent: float = Field(1.0, ge=0, le=4)


class PolymarketCfg(BaseModel):
    gamma_url: str
    clob_url: str
    market_ws_url: str
    rtds_ws_url: str
    durations: list[Literal["5m", "15m", "1h"]]
    discovery_interval_s: float = 20
    lookahead_windows: int = 1
    fees: dict[str, FeeCfg]
    tick_size: float = 0.01
    min_order_shares: float = 5


class ChainlinkCfg(BaseModel):
    rtds_symbol: str = "btc/usd"
    default_twap_seconds: dict[str, float] = {"5m": 0, "15m": 0, "1h": 0}
    onchain_check: bool = False
    # When no official Chainlink stream is available, estimate the Chainlink-vs-exchange
    # basis from each market's official price-to-beat (a Chainlink value at window start).
    # Legacy RTDS price topics were moved to PolyBolt, which needs Polymarket CLOB API
    # credentials (trading-account keys): not used by this paper-only system.
    rtds_enabled: bool = False
    # PolyBolt live Chainlink stream: used only when the wallet-key env var is set
    # (dedicated unfunded wallet; read-only price socket, never orders).
    polybolt_enabled: bool = True
    polybolt_ws_url: str = "wss://ws-live-v2.polymarket.com/ws"
    polybolt_symbols: list[str] = ["btc/usd", "btcusd", "BTC/USD"]
    polybolt_provider: str | None = "chainlink"
    polybolt_key_env: str = "POLYBOLT_WALLET_KEY"
    anchor_basis_from_price_to_beat: bool = True
    max_anchor_age_s: float = 960


class EngineCfg(BaseModel):
    eval_interval_ms: float = 100
    vol_halflife_s: float = 120
    vol_floor_bps_per_sqrt_s: float = 0.5
    basis_halflife_s: float = 60
    record_events: bool = True


class PaperCfg(BaseModel):
    order_latency_ms: float = Field(300, ge=0)
    slippage_buffer: float = Field(0.005, ge=0)
    limit_order_ttl_s: float = Field(10, gt=0)
    taker_slippage: float = Field(0.0, ge=0, lt=0.5)   # stress tests: extra per-share cost on every taker fill


class BacktestCfg(BaseModel):
    approx_half_spread: float = 0.01
    approx_max_fill_shares: float = 50
    approx_extra_slippage: float = 0.005


class StrategyCfg(BaseModel):
    """Superset of both strategies' parameters (unused ones are ignored)."""
    enabled: bool = True
    capital_fraction: float = Field(0.5, gt=0, le=1)
    move_lookback_s: float = Field(2.0, gt=0)
    move_threshold_bps: float = Field(6.0, gt=0)
    confirm_threshold_bps: float = Field(3.0, ge=0)
    min_confirmations: int = Field(2, ge=1, le=5)
    min_time_to_expiry_s: float = 30
    max_time_to_expiry_s: float = 900
    entry_prob_min: float = Field(0.0, ge=0, le=1)
    exit_reprice_buffer: float = 0.01
    profit_target: float = Field(0.04, gt=0)
    stop_loss: float = Field(0.06, gt=0)
    reversal_bps: float = 4.0
    max_hold_s: float = Field(60, gt=0)
    expiry_exit_s: float = 20
    momentum_min_score: float = 0.25
    drift_shrink: float = Field(0.3, ge=0, le=1)
    hold_score: float = 0.2
    exit_score: float = 0.0
    trailing_stop: float = 0.03
    partial_exit_fraction: float = Field(0.5, ge=0, le=1)
    hold_to_settlement_prob: float = Field(0.97, ge=0.5, le=1.0)
    max_entry_price: float = Field(0.90, gt=0, le=0.99)
    min_net_edge: float = Field(0.03, ge=0, lt=1)   # edge left after fees, exit spread and slippage
    stop_grace_s: float = Field(5.0, ge=0)          # only a 2x stop can fire during the first seconds
    late_entry_s: float = Field(60.0, ge=0)         # inside this, enter only with a live Chainlink stream
    live_ref_max_age_s: float = Field(5.0, gt=0)
    max_book_lag_s: float = Field(1.0, gt=0)        # skip entries when our book trails Polymarket's server time
    reversal_pause_s: float = Field(0.0, ge=0)      # no new entries this long after a signal_reversal exit (0 = off)


class Settings(BaseModel):
    mode: Literal["paper"] = "paper"
    data_dir: str = "data"
    log_level: str = "INFO"
    polymarket: PolymarketCfg
    chainlink: ChainlinkCfg = ChainlinkCfg()
    engine: EngineCfg = EngineCfg()
    paper: PaperCfg = PaperCfg()
    backtest: BacktestCfg = BacktestCfg()
    strategies: dict[str, StrategyCfg]
    exchanges: dict[str, ExchangeCfg] = {}
    feed_health: FeedHealthCfg = FeedHealthCfg()
    risk: RiskCfg = RiskCfg()

    @field_validator("mode")
    @classmethod
    def _paper_only(cls, v: str) -> str:
        if v != "paper":
            raise ValueError("btcpm is PAPER-ONLY; live trading is not supported")
        return v

    @model_validator(mode="after")
    def _alloc(self) -> "Settings":
        total = sum(s.capital_fraction for s in self.strategies.values() if s.enabled)
        if total > 1.0 + 1e-9:
            raise ValueError(f"strategy capital fractions sum to {total:.2f} > 1 (double-counted capital)")
        return self

    @property
    def data_path(self) -> Path:
        return Path(os.environ.get("BTCPM_DATA_DIR", self.data_dir))


def load_settings(config_dir: str | Path | None = None, overrides: dict | None = None) -> Settings:
    d = Path(config_dir or os.environ.get("BTCPM_CONFIG_DIR", "config"))
    raw = yaml.safe_load((d / "settings.yaml").read_text())
    ex = yaml.safe_load((d / "exchanges.yaml").read_text())
    raw["feed_health"] = ex.pop("feed_health", {})
    raw["exchanges"] = ex
    raw["risk"] = yaml.safe_load((d / "risk.yaml").read_text())
    if overrides:
        _deep_update(raw, overrides)
    return Settings.model_validate(raw)


def _deep_update(base: dict, upd: dict) -> None:
    for k, v in upd.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_update(base[k], v)
        else:
            base[k] = v
