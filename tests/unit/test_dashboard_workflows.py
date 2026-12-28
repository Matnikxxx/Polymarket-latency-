import json
import re
from pathlib import Path

import yaml

from btcpm.backtesting.portfolio_simulator import run_backtest
from btcpm.config import load_settings
from btcpm.dashboard.snapshot import build_site_data, strategy_view
from btcpm.storage.state_manager import StateManager, atomic_write_json
from tests.fixtures.synthetic import scenario

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"


def _on(d):
    return d.get(True) or d.get("on")


def test_build_site_data(tmp_path):
    s = load_settings("config")
    r = run_backtest(s, scenario(), "synthetic")
    sm = StateManager(tmp_path)
    acct = r["strategies"]["pure_latency"]
    sm.save_strategy("pure_latency", {"account": {"strategy": "pure_latency", "initial": 500, "cash": 500, "positions": {},
                                                  "trades": acct["trades"], "equity_curve": acct["equity_curve"]}})
    atomic_write_json(tmp_path / "research" / "latest_backtest.json", {"fidelity": "synthetic", "strategies": {}})
    out = tmp_path / "site"
    snap = build_site_data(tmp_path, out, s)
    assert (out / "snapshot.json").exists() and (out / "snapshot.js").read_text().startswith("window.SNAPSHOT")
    assert snap["strategies"]["pure_latency"]["metrics"]["total_trades"] == len(acct["trades"])
    assert snap["config"]["risk"]["initial_capital"] == s.risk.initial_capital and snap["paper_only"] is True
    assert (out / "trades.csv").read_text().count("\n") == len(acct["trades"]) + 1
    text = (out / "snapshot.json").read_text().lower()
    assert "secret" not in text and "api_key" not in text and "passphrase" not in text


def test_strategy_view_unrealized():
    v = strategy_view({"account": {"initial": 100, "cash": 50, "positions": {"T": {"slug": "m", "outcome": "Up", "duration": "15m",
                      "shares": 100, "avg_price": 0.5, "opened_ts": 0, "entry_reason": "", "entry_fair": 0.6, "entry_edge": 0.05,
                      "status": "open", "market_end": 900}}, "marks": {"T": 0.6}, "trades": [], "equity_curve": []}})
    assert abs(v["positions"][0]["unrealized"] - 10) < 1e-9


def test_site_files():
    html = (ROOT / "site" / "index.html").read_text()
    assert "data/snapshot.js" in html and "assets/plotly.min.js" in html and "PAPER ONLY" in html
    js = (ROOT / "site" / "assets" / "app.js").read_text()
    for page in ("overview", "feeds", "latency", "strategies", "paper", "research", "risk", "analytics"):
        assert re.search(rf"\b{page}\(\)", js), page


def test_workflows_manual_only_with_concurrency():
    main = yaml.safe_load((WF / "main.yml").read_text())
    on = _on(main)
    assert list(on) == ["workflow_dispatch"]
    opts = on["workflow_dispatch"]["inputs"]["action"]["options"]
    assert set(opts) == {"START", "STOP", "PAPER_TRADING", "RESEARCH", "BACKTEST", "DATA_COLLECTION", "STRESS_TEST", "FILL_CHECK", "PAUSE_TEST", "HOLD_TEST", "SPEED_TEST", "SLOW_TEST", "MAKER_TEST"}
    job = main["jobs"]["session"]
    assert job["concurrency"]["group"] == "btcpm-session" and job["timeout-minutes"] < 360
    for f in WF.glob("*.yml"):
        d = yaml.safe_load(f.read_text())
        assert "schedule" not in (_on(d) or {}), f"{f.name} must not run on a schedule"
    always = [s for s in job["steps"] if str(s.get("if", "")).startswith("always()")]
    assert any("persist_state" in s.get("run", "") for s in always)


def test_no_order_placement_code():
    """PAPER ONLY: the source must not contain authenticated/order endpoints or signing."""
    src = "\n".join(p.read_text() for p in (ROOT / "src").rglob("*.py"))
    assert not re.search(r"\.post\([^)]*/order", src)
    for bad in ("POLY_API_KEY", "private_key", "sign_order", "create_order", "py_clob_client", "/orders",
                "exchangeAddress"):
        assert bad not in src, bad
    # the only signature anywhere is the CLOB L1 "ClobAuth" attestation used to derive price-socket keys
    signers = [p.relative_to(ROOT).as_posix() for p in (ROOT / "src").rglob("*.py") if "sign_typed_data" in p.read_text()]
    assert signers == ["src/btcpm/chainlink/polybolt.py"]
    pb = (ROOT / "src/btcpm/chainlink/polybolt.py").read_text()
    assert '"primaryType": "ClobAuth"' in pb and pb.count("sign_typed_data") == 1
