"""Streamlit app: interactive Research Lab + Risk configuration + snapshot viewer.

Run locally:  streamlit run src/btcpm/dashboard/app.py
Free hosting: Streamlit Community Cloud (works with private repos). Set secrets
GITHUB_TOKEN (read-only, contents:read) and BTCPM_GITHUB_REPO=owner/repo to read the
published snapshot from the repository's `paper-state` branch.
PAPER ONLY: nothing in this app can place an order.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from btcpm.config import RiskCfg, load_settings  # noqa: E402

COL = {"pure_latency": "#338ced", "latency_momentum": "#e76624", "benchmark_buy_up_hold": "#00a888"}
CONFIG_DIR = Path(os.environ.get("BTCPM_CONFIG_DIR", "config"))

st.set_page_config(page_title="BTC x Polymarket Latency Lab", layout="wide", page_icon="◆")


def _secret(k: str) -> str | None:
    try:
        return st.secrets.get(k) or os.environ.get(k)
    except Exception:
        return os.environ.get(k)


@st.cache_data(ttl=60)
def load_snapshot() -> dict | None:
    p = Path("site/data/snapshot.json")
    if p.exists():
        return json.loads(p.read_text())
    tok, repo = _secret("GITHUB_TOKEN"), _secret("BTCPM_GITHUB_REPO")
    if tok and repo:
        import httpx
        r = httpx.get(f"https://api.github.com/repos/{repo}/contents/site-data/snapshot.json",
                      params={"ref": "paper-state"}, headers={"Authorization": f"Bearer {tok}"}, timeout=20)
        if r.status_code == 200:
            return json.loads(base64.b64decode(r.json()["content"]))
    return None


def fig(traces, title=""):
    f = go.Figure(traces)
    f.update_layout(template="plotly_dark", paper_bgcolor="#191919", plot_bgcolor="#191919", height=330,
                    margin=dict(l=50, r=10, t=30, b=30), title=title, hovermode="x unified")
    return f


settings = load_settings(CONFIG_DIR)
st.sidebar.markdown("### ◆ Latency Lab\n**PAPER ONLY** — never places real orders.")
page = st.sidebar.radio("Page", ["Overview", "Strategy comparison", "Research Lab", "Risk configuration", "Trade analytics"])
snap = load_snapshot()

if page == "Overview":
    if not snap:
        st.info("No published snapshot found (site/data/snapshot.json or paper-state branch).")
    else:
        s = snap.get("session") or {}
        st.caption(f"Snapshot generated {pd.to_datetime(snap.get('generated_at', 0), unit='s')} UTC · running={s.get('running')}")
        c = st.columns(4)
        c[0].metric("BTC composite", f"{snap.get('composite') or 0:,.2f}")
        cl = snap.get("chainlink") or {}
        c[1].metric("Chainlink BTC/USD (official)", f"{cl.get('value') or 0:,.2f}")
        eq = sum((v.get("metrics") or {}).get("total_equity", 0) for v in snap.get("strategies", {}).values())
        c[2].metric("Total paper equity", f"${eq:,.2f}")
        c[3].metric("Moves detected", (snap.get("latency") or {}).get("moves", 0))
        st.subheader("Venues")
        st.dataframe(pd.DataFrame(snap.get("venues", {})).T, use_container_width=True)
        st.subheader("Markets")
        st.dataframe(pd.DataFrame(snap.get("markets", [])), use_container_width=True)

elif page == "Strategy comparison":
    if snap:
        src = st.radio("Source", ["live", "backtest"], horizontal=True)
        data = snap.get("strategies", {}) if src == "live" else ((snap.get("research") or {}).get("backtest") or {}).get("strategies", {})
        cols = st.columns(2)
        for i, n in enumerate(["pure_latency", "latency_momentum"]):
            m = (data.get(n) or {}).get("metrics") or {}
            with cols[i]:
                st.markdown(f"#### {n}")
                st.json({k: m.get(k) for k in ("total_trades", "win_rate", "net_profit", "net_roi_pct", "avg_pnl_per_trade",
                                               "avg_holding_s", "max_drawdown_pct", "fees_paid", "latency_pnl", "momentum_pnl")})
        st.plotly_chart(fig([go.Scatter(x=pd.to_datetime([p[0] for p in v.get("equity_curve", [])], unit="s"),
                                        y=[p[1] for p in v.get("equity_curve", [])], name=n, line=dict(color=COL.get(n), width=2, shape="hv"))
                             for n, v in data.items() if v.get("equity_curve")], "Equity"), use_container_width=True)

elif page == "Research Lab":
    st.markdown("Run backtests and walk-forward research here (runs in this process). Results are written to the "
                "experiment registry. **Approximate** mode = no historical order book (disclosed assumptions).")
    tab1, tab2, tab3 = st.tabs(["Backtest", "Collect history", "Experiments"])
    with tab1:
        src = st.selectbox("Data source", ["recorded", "approximate"])
        c = st.columns(4)
        start = c[0].date_input("Start (approximate)")
        end = c[1].date_input("End (approximate)")
        dur = c[2].selectbox("Market duration", ["5m", "15m", "1h"], index=1)
        strat = c[3].multiselect("Strategies", ["pure_latency", "latency_momentum"], default=["pure_latency", "latency_momentum"])
        st.markdown("**Parameters** (override config for this run)")
        over = {}
        pc = st.columns(4)
        for n in strat:
            base = settings.strategies[n]
            over[n] = {
                "move_threshold_bps": pc[0].number_input(f"{n}: move threshold bps", 0.5, 100.0, base.move_threshold_bps),
                "min_confirmations": int(pc[1].number_input(f"{n}: confirmations", 1, 5, base.min_confirmations)),
                "max_hold_s": pc[2].number_input(f"{n}: max hold s", 1.0, 3600.0, float(base.max_hold_s)),
                "stop_loss": pc[3].number_input(f"{n}: stop loss", 0.01, 0.9, base.stop_loss),
            }
        lat = st.slider("Simulated order latency (ms)", 0, 3000, int(settings.paper.order_latency_ms), 50)
        if st.button("Run backtest", type="primary"):
            from btcpm.backtesting.event_replay import approximate_events, list_sessions, replay_recording
            from btcpm.backtesting.portfolio_simulator import run_backtest
            from btcpm.research.experiment_manager import ExperimentRegistry
            with st.spinner("replaying events…"):
                if src == "recorded":
                    ses = list_sessions(settings.data_path / "recordings")
                    ev = list(replay_recording(ses)) if ses else []
                    approx = False
                else:
                    from btcpm.research.historical_collector import load_history
                    tr, pr, mk = load_history(settings.data_path / "historical", str(start), str(end), dur)
                    ev = list(approximate_events(tr, pr, mk, settings.backtest.approx_half_spread, settings.backtest.approx_max_fill_shares)) if not tr.empty else []
                    approx = True
                if not ev:
                    st.error("No data for this selection. Record a live session or collect history first.")
                else:
                    r = run_backtest(settings, ev, src, strat, over, latency_s=lat / 1000, approx_overrides=approx)
                    reg = ExperimentRegistry(settings.data_path)
                    for n in strat:
                        reg.record(n, r["params"][n], src, src, "full", r["strategies"][n]["metrics"], "streamlit")
                    st.success(f"{r['events']:,} events replayed in {r['runtime_s']:.1f}s (fidelity: {r['fidelity']})")
                    st.dataframe(pd.DataFrame({n: x["metrics"] for n, x in r["strategies"].items()}).T[
                        ["total_trades", "net_profit", "net_roi_pct", "win_rate", "profit_factor", "max_drawdown_pct", "fees_paid"]])
                    st.plotly_chart(fig([go.Scatter(x=pd.to_datetime([p[0] for p in x["equity_curve"]], unit="s"), y=[p[1] for p in x["equity_curve"]],
                                                    name=n, line=dict(color=COL.get(n), width=2, shape="hv"))
                                         for n, x in r["strategies"].items() if x.get("equity_curve")], "Equity"), use_container_width=True)
                    trades = pd.DataFrame([t for n, x in r["strategies"].items() for t in x.get("trades", [])])
                    st.download_button("Download trades CSV", trades.to_csv(index=False), "backtest_trades.csv")
    with tab2:
        c = st.columns(3)
        s0, s1 = c[0].date_input("From", key="c0"), c[1].date_input("To", key="c1")
        durs = c[2].multiselect("Durations", ["5m", "15m", "1h"], default=["15m"])
        if st.button("Collect"):
            from btcpm.research.historical_collector import HistoricalCollector
            with st.spinner("collecting (resumable; checkpoints kept)…"):
                rep = asyncio.run(HistoricalCollector(settings).run(str(s0), str(s1), durs))
            st.json(rep)
    with tab3:
        from btcpm.research.experiment_manager import ExperimentRegistry
        df = ExperimentRegistry(settings.data_path).load()
        if df.empty and snap:
            df = pd.DataFrame((snap.get("research") or {}).get("experiments", []))
        st.dataframe(df, use_container_width=True)
        if not df.empty:
            st.download_button("Export CSV", df.to_csv(index=False), "experiments.csv")

elif page == "Risk configuration":
    cur = yaml.safe_load((CONFIG_DIR / "risk.yaml").read_text())
    st.markdown("Edit and validate `config/risk.yaml`. Values are validated by the same pydantic model the engine uses.")
    preset = st.selectbox("Starting-capital preset", [None, 100, 250, 500, 1000, 2500, 5000])
    new = {}
    cols = st.columns(3)
    for i, (k, v) in enumerate(cur.items()):
        val = preset if (k == "initial_capital" and preset) else v
        new[k] = cols[i % 3].number_input(k, value=float(val) if isinstance(v, float) else int(val),
                                          step=1 if isinstance(v, int) else 0.01)
    try:
        RiskCfg(**new)
        ok = True
        st.success("valid")
    except Exception as e:
        ok = False
        st.error(str(e))
    if st.button("Save risk.yaml", disabled=not ok):
        (CONFIG_DIR / "risk.yaml").write_text(yaml.safe_dump(new, sort_keys=False))
        st.success("saved — takes effect at the next session start")

elif page == "Trade analytics":
    if snap:
        rows = [t for v in snap.get("strategies", {}).values() for t in v.get("trades", [])]
        bt = ((snap.get("research") or {}).get("backtest") or {}).get("strategies", {})
        src = st.radio("Source", ["live", "backtest"], horizontal=True)
        if src == "backtest":
            rows = [t for v in bt.values() for t in v.get("trades", [])]
        df = pd.DataFrame(rows)
        if df.empty:
            st.info("No trades yet.")
        else:
            st.plotly_chart(fig([go.Histogram(x=df[df.strategy == n].pnl, name=n, marker_color=COL.get(n), opacity=0.8)
                                 for n in df.strategy.unique()], "PnL distribution"), use_container_width=True)
            for key in ("duration", "vol_regime", "exit_reason"):
                if key in df:
                    st.markdown(f"**PnL by {key}**")
                    st.dataframe(df.groupby(["strategy", key]).pnl.agg(["count", "sum", "mean"]))
            st.dataframe(df, use_container_width=True)
            st.download_button("Download CSV", df.to_csv(index=False), "trades.csv")
