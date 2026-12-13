import pytest
from pydantic import ValidationError

from btcpm.config import RiskCfg, load_settings
from btcpm.execution.position_manager import Account
from btcpm.risk.position_sizing import size_shares
from btcpm.risk.risk_manager import RiskManager


def test_sizing_limits():
    # risk 1% of 1000 = 10 USD; risk/share = min(0.5, 0.06*2) = 0.12 -> 83 shares; cap 50 USD / 0.5 = 100
    assert size_shares(1000, 0.5, 1.0, 50, 0.06, 1000, 1000) == 83.33
    assert size_shares(1000, 0.5, 1.0, 20, 0.06, 1000, 1000) == 40          # position cap
    assert size_shares(1000, 0.5, 1.0, 50, 0.06, 1000, 20) == 10            # depth fraction 0.5
    assert size_shares(1000, 0.5, 1.0, 50, 0.06, 1000, 8) == 0              # below min shares
    assert size_shares(1000, 1.0, 1.0, 50, 0.06, 1000, 100) == 0


def test_risk_checks_and_kill_switch():
    cfg = RiskCfg()
    rm = RiskManager(cfg, 500, 0.06, 60)
    acct = Account("s", 500)
    ok_health = rm.feed_health(5, 1.0, 1.0, True)
    assert rm.feed_health(2, 1.0, 1.0, True).reason == "insufficient_exchange_feeds"
    assert rm.feed_health(5, None, 1.0, True).reason == "chainlink_stale"
    assert rm.check_entry(acct, "m", 0.5, 0.1, 1000, 1000, 0.05, 0.01, ok_health).reason == "spread_too_wide"
    assert rm.check_entry(acct, "m", 0.5, 0.02, 5, 1000, 0.05, 0.01, ok_health).reason == "insufficient_liquidity"
    assert rm.check_entry(acct, "m", 0.5, 0.02, 1000, 1000, 0.001, 0.01, ok_health).reason == "edge_below_min"
    d = rm.check_entry(acct, "m", 0.5, 0.02, 1000, 1000, 0.05, 0.01, ok_health)
    assert d.ok and d.shares > 0
    acct.cash = 440                     # -12% equity
    rm.check_account(acct, 1.0)
    assert rm.kill.tripped and rm.kill.flatten
    assert rm.check_entry(acct, "m", 0.5, 0.02, 1000, 1000, 0.05, 0.01, ok_health).reason.startswith("kill_switch")


def test_config_validation():
    s = load_settings("config")
    assert s.mode == "paper"
    with pytest.raises(ValidationError):
        load_settings("config", {"mode": "live"})
    with pytest.raises(ValidationError):
        load_settings("config", {"strategies": {"pure_latency": {"capital_fraction": 0.8}}})
    with pytest.raises(ValidationError):
        RiskCfg(max_position_usd=100, max_exposure_per_market_usd=50)
