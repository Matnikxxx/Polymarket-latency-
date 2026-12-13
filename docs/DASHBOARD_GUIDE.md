# Dashboard guide

Two dashboards read the same data (`snapshot.json`, built by `btcpm report`):

- **Static site** (`site/`): 8 pages, dark theme, works on desktop and mobile, Plotly
  charts, sortable tables, CSV export. No server needed.
- **Streamlit app** (`src/btcpm/dashboard/app.py`): the same data plus interactive
  research (run backtests and collections, view experiments) and a risk editor.

Every page shows a **PAPER ONLY** banner. Snapshots contain no credentials.

## Static site pages

| Page | Content |
|---|---|
| Overview | Equity per strategy, PnL, open positions, kill-switch state, session status, live markets |
| Feeds | Per-venue health (connected, stale, reconnects, gaps, duplicates, parse errors), delivery latency, clock offsets, Chainlink and Polymarket feed status |
| Latency | Distributions and percentiles of exchange, Chainlink and Polymarket reaction lags, breakdowns by duration/hour/volatility, lead-lag, timeline of recent moves |
| Strategies | Side-by-side metrics of both strategies and benchmarks, latency vs momentum PnL |
| Paper trading | Open positions with unrealised PnL, trade log, signal log with rejection reasons |
| Research | Latest backtest and walk-forward results with fidelity label and verdict, experiment registry, command builder for research runs |
| Risk | Current risk limits; editor that validates and produces a `config/risk.yaml` to commit |
| Analytics | PnL by exit reason, duration, hour, leader venue, volatility regime; cumulative PnL; holding-time distribution |

Every table can be exported as CSV. The raw CSVs (`trades.csv`, `signals.csv`, ...)
are written next to `snapshot.json`.

## Hosting options (all free)

1. **GitHub Pages** — the `dashboard` workflow deploys `site/` with the latest data
   from `paper-state` after every run. Enable once: Settings → Pages → Source:
   **GitHub Actions**. On GitHub Free, Pages works only for **public** repositories;
   this repository is private, so on the free plan the deploy step is skipped (the
   workflow does not fail) and option 2 or 3 applies. Making the repository public
   would expose the code and paper results, but no secrets (there are none).
2. **Artifact** — every dashboard run uploads `dashboard-site`. Download it from the
   run page, unzip, open `index.html` in a browser. Data is embedded via
   `data/snapshot.js`, so it works from `file://`.
3. **Local** — `btcpm report && python3 -m http.server -d site 8000`.
4. **Streamlit** — `streamlit run src/btcpm/dashboard/app.py` locally, or Streamlit
   Community Cloud (free, supports private repos). On Streamlit Cloud, set secrets
   `GITHUB_TOKEN` (fine-grained, read-only "Contents" on this repository) and
   `BTCPM_GITHUB_REPO` (`owner/repo`). The app then reads `site-data/snapshot.json`
   from the `paper-state` branch. Do not commit the token.

## Refresh

During a live Actions session the snapshot is rebuilt and persisted every
`publish_every_minutes`, and the dashboard workflow is dispatched. The static site
re-fetches `data/snapshot.json` every 60 s when served over HTTP.
