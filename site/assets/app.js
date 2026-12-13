/* BTC x Polymarket Latency Lab dashboard. Static: renders published JSON snapshots.
   No code here can place orders: there is no order endpoint anywhere in this system. */
"use strict";
const C = { s1: "#338ced", s2: "#e76624", s3: "#00a888", s4: "#d28e05", s5: "#e24d8b", s6: "#0aac23", s7: "#9887ef",
  text: "#efefef", text2: "#9c9c9c", grid: "#303030", axis: "#474747", surface: "#191919",
  good: "#0aac23", warning: "#fbb315", serious: "#f18a59", critical: "#dc3c3d" };
const VENUES = ["binance", "coinbase", "okx", "bybit", "kraken"];
const VCOL = { binance: C.s1, coinbase: C.s2, okx: C.s3, bybit: C.s4, kraken: C.s5, composite: C.s7, chainlink: C.s6 };
const SCOL = { pure_latency: C.s1, latency_momentum: C.s2, benchmark_buy_up_hold: C.s3 };
const SNAME = { pure_latency: "Pure latency", latency_momentum: "Latency + momentum", benchmark_buy_up_hold: "Benchmark: buy Up & hold" };
let S = window.SNAPSHOT || null;
const $ = (q, el = document) => el.querySelector(q);
const main = $("#main");

/* ---------- formatting ---------- */
const nf = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v) || !Number.isFinite(+v)) ? "—" : (+v).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });
const usd = (v, d = 2) => v === null || v === undefined ? "—" : (v < 0 ? "-$" : "$") + nf(Math.abs(v), d);
const pct = (v, d = 2) => v === null || v === undefined ? "—" : nf(v, d) + "%";
const sign = v => v === null || v === undefined ? "" : (v > 0 ? "pos" : v < 0 ? "neg" : "");
const ts = t => t ? new Date(t * 1000).toISOString().replace("T", " ").slice(0, 19) + "Z" : "—";
const age = t => t ? nf(Date.now() / 1000 - t, 1) + "s" : "—";
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const dtype = t => `<span class="dtype" title="data provenance">${esc(t || "missing")}</span>`;
const status = (ok, label) => `<span class="status st-${ok}">${esc(label)}</span>`;

function tile(label, value, sub = "", cls = "") {
  return `<div class="card tile"><div class="label">${label}</div><div class="value ${cls}">${value}</div><div class="sub">${sub}</div></div>`;
}
function card(title, body, h = "h3") { return `<div class="card"><${h}>${title}</${h}>${body}</div>`; }
function empty(msg) { return `<div class="empty">${esc(msg)}</div>`; }

/* sortable table */
function table(cols, rows, id) {
  if (!rows || !rows.length) return empty("No rows yet.");
  const head = cols.map((c, i) => `<th data-i="${i}">${esc(c.label)}</th>`).join("");
  const body = rows.map(r => "<tr>" + cols.map(c => `<td class="${c.cls ? c.cls(r) : ""}">${c.fmt ? c.fmt(r) : esc(r[c.key])}</td>`).join("") + "</tr>").join("");
  return `<div class="tablewrap"><table id="${id || ""}" data-sortable="1"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}
document.addEventListener("click", e => {
  const th = e.target.closest("th[data-i]"); if (!th) return;
  const tb = th.closest("table"), i = +th.dataset.i, rows = [...tb.tBodies[0].rows];
  const dir = th.dataset.dir === "asc" ? -1 : 1; th.dataset.dir = dir === 1 ? "asc" : "desc";
  const val = r => { const t = r.cells[i].innerText.replace(/[$,%s]/g, ""); const n = parseFloat(t); return Number.isNaN(n) ? t : n; };
  rows.sort((a, b) => { const x = val(a), y = val(b); return (x > y ? 1 : x < y ? -1 : 0) * dir; });
  rows.forEach(r => tb.tBodies[0].appendChild(r));
});

/* ---------- charts (Plotly, dark, one axis, thin marks, hover on) ---------- */
function layout(extra = {}) {
  return Object.assign({
    paper_bgcolor: C.surface, plot_bgcolor: C.surface, font: { color: C.text2, family: "system-ui, sans-serif", size: 11 },
    margin: { l: 56, r: 16, t: 10, b: 40 }, hovermode: "x unified", showlegend: true,
    legend: { orientation: "h", y: 1.12, x: 0, font: { color: C.text } },
    xaxis: { gridcolor: C.grid, linecolor: C.axis, zeroline: false },
    yaxis: { gridcolor: C.grid, linecolor: C.axis, zeroline: false },
  }, extra);
}
const PCONF = { displaylogo: false, responsive: true, modeBarButtonsToRemove: ["lasso2d", "select2d"] };
function plot(id, traces, extra) {
  const el = document.getElementById(id); if (!el) return;
  if (!traces.length || traces.every(t => !(t.x || t.y || []).length)) { el.outerHTML = empty("No data for this chart yet."); return; }
  Plotly.newPlot(el, traces, layout(extra), PCONF);
}
const line = (name, pts, color, extra = {}) => Object.assign({ type: "scatter", mode: "lines", name,
  x: pts.map(p => new Date(p[0] * 1000)), y: pts.map(p => p[1]), line: { color, width: 2 } }, extra);

/* ---------- data access ---------- */
const strategies = () => (S && S.strategies) || {};
const backtest = () => (S && S.research && S.research.backtest) || null;
function totals() {
  let eq = 0, init = 0, real = 0, unreal = 0, pos = 0;
  for (const v of Object.values(strategies())) {
    const m = v.metrics || {}; eq += m.total_equity ?? 0; init += m.starting_balance ?? 0;
    real += m.realized_pnl ?? 0; unreal += m.unrealized_pnl ?? 0; pos += (v.positions || []).length;
  }
  return { eq, init, real, unreal, pos, roi: init ? 100 * (eq - init) / init : null };
}
function feedState(f) {
  if (!f) return ["critical", "no data"];
  if (f.connected && !f.stale) return ["good", "live"];
  if (f.connected) return ["warning", "stale"];
  return ["critical", "down"];
}

/* ---------- pages ---------- */
const pages = {
  overview() {
    const t = totals(), cl = S.chainlink || {}, lat = S.latency || {};
    const live = S.session && S.session.running;
    const moves = lat.moves ?? 0, opp = lat.opportunities_with_edge ?? 0;
    let h = `<div class="grid">
      ${tile("System", live ? status("good", "session running") : status("warning", "idle (snapshot)"), S.session ? "uptime " + nf((S.session.uptime_s || 0) / 60, 1) + " min" : "")}
      ${tile("BTC composite", usd(S.composite, 2), "median of basis-adjusted venue mids")}
      ${tile("Chainlink BTC/USD", usd(cl.value, 2) + dtype(cl.data_type), "age " + (cl.age_s != null ? nf(cl.age_s, 1) + "s" : "—") + " · nowcast " + usd(cl.nowcast, 2) + " (estimated)")}
      ${tile("Paper capital", usd(t.init, 0), "across both strategy accounts")}
      ${tile("Total equity", usd(t.eq), "ROI " + pct(t.roi), sign(t.eq - t.init))}
      ${tile("Realized PnL", usd(t.real), "", sign(t.real))}
      ${tile("Unrealized PnL", usd(t.unreal), "", sign(t.unreal))}
      ${tile("Active positions", t.pos)}
      ${tile("BTC moves detected", moves, opp + " with executable edge at detection")}
    </div>`;
    const v = S.venues || {};
    h += `<div class="grid two">` + card("Exchange price comparison", table([
      { label: "Venue", fmt: r => `<span class="sw" style="background:${VCOL[r.n]}"></span>${r.n}` },
      { label: "Status", fmt: r => { const [k, l] = feedState((S.feeds || {})[r.n]); return status(k, l); } },
      { label: "Mid", fmt: r => nf(r.mid, 2) }, { label: "Basis bps", fmt: r => nf(r.basis_bps, 2) },
      { label: "Spread bps", fmt: r => nf(r.spread_bps, 2) }, { label: "10s chg bps", fmt: r => nf(r.change_10s_bps, 2), cls: r => sign(r.change_10s_bps) },
    ], VENUES.filter(n => v[n]).map(n => ({ n, ...v[n] })))) +
      card("Current Polymarket BTC markets", table([
        { label: "Market", fmt: r => `${esc(r.duration)} · ${esc(r.slug.slice(-12))}` },
        { label: "τ", fmt: r => nf(r.tau, 0) + "s" },
        { label: "Price to beat", fmt: r => nf(r.price_to_beat, 2) + dtype(r.price_to_beat_type) },
        { label: "Up bid/ask", fmt: r => nf(r.up_bid) + " / " + nf(r.up_ask) },
        { label: "Model P(Up)", fmt: r => r.prediction ? nf(r.prediction.p_up, 3) : "—" },
        { label: "Source", fmt: r => esc(r.resolution_source) },
      ], (S.markets || []).filter(m => m.tau > 0))) + `</div>`;
    const dl = lat.delivery_latency || {};
    h += card("Feed delivery latency (receipt − exchange timestamp)", table([
      { label: "Venue", key: "venue" }, { label: "Median ms", fmt: r => nf(r.median_ms, 1) }, { label: "P95 ms", fmt: r => nf(r.p95_ms, 1) },
      { label: "Samples", fmt: r => r.n }, { label: "REST clock skew ms", fmt: r => nf(r.local_skew_ms, 1) },
    ], Object.entries(dl).map(([venue, x]) => ({ ...x, venue })))) +
      `<p class="note">Delivery latency includes clock offset between this runner and each venue; it is not price discovery (see Latency page).</p>`;
    main.innerHTML = h;
  },

  feeds() {
    const v = S.venues || {}, f = S.feeds || {};
    let h = card("Feed health", table([
      { label: "Feed", key: "n" }, { label: "Status", fmt: r => { const [k, l] = feedState(r); return status(k, l); } },
      { label: "URL", fmt: r => esc((r.url || "").replace("wss://", "").slice(0, 38)) },
      { label: "Msgs", fmt: r => r.messages }, { label: "Reconnects", fmt: r => r.reconnects }, { label: "Failures", fmt: r => r.connect_failures },
      { label: "Seq gaps", fmt: r => r.seq_gaps }, { label: "Dups", fmt: r => r.duplicates }, { label: "Last msg age", fmt: r => r.age_s != null ? nf(r.age_s, 1) + "s" : "—" },
      { label: "Last error", fmt: r => esc((r.last_error || "").slice(0, 60)) },
    ], Object.entries(f).map(([n, x]) => ({ n, ...x }))));
    h += `<div style="height:12px"></div>` + card("Venues", table([
      { label: "Venue", fmt: r => `<span class="sw" style="background:${VCOL[r.n]}"></span>${r.n} (${esc(r.quote)})` },
      { label: "Bid", fmt: r => nf(r.bid) }, { label: "Ask", fmt: r => nf(r.ask) }, { label: "Spread bps", fmt: r => nf(r.spread_bps, 2) },
      { label: "Last", fmt: r => nf(r.last_price) }, { label: "1m chg bps", fmt: r => nf(r.change_1m_bps, 2), cls: r => sign(r.change_1m_bps) },
      { label: "1m vol BTC", fmt: r => nf(r.volume_1m, 3) }, { label: "1m buy/sell", fmt: r => nf(r.buy_volume_1m, 2) + " / " + nf(r.sell_volume_1m, 2) },
      { label: "Trades 1m", fmt: r => r.trades_1m }, { label: "Updated", fmt: r => ts(r.last_update) },
    ], VENUES.filter(n => v[n]).map(n => ({ n, ...v[n] }))));
    h += `<div class="grid two" style="margin-top:12px">
      ${card("BTC price — last 15 min (USD)", '<div id="c-price" class="chart"></div>')}
      ${card("Venue deviation from composite (bps)", '<div id="c-dev" class="chart"></div>')}</div>`;
    main.innerHTML = h;
    const ph = S.price_history || {};
    plot("c-price", [line("Composite", ph.composite || [], VCOL.composite), line("Chainlink (official)", ph.chainlink || [], VCOL.chainlink, { line: { color: VCOL.chainlink, width: 2, shape: "hv" } })]);
    const comp = new Map((ph.composite || []).map(p => [Math.round(p[0]), p[1]]));
    plot("c-dev", VENUES.filter(n => ph[n]).map(n => line(n, ph[n].filter(p => comp.has(Math.round(p[0]))).map(p => [p[0], 1e4 * (p[1] / comp.get(Math.round(p[0])) - 1)]), VCOL[n])),
      { yaxis: { gridcolor: C.grid, title: { text: "bps" } } });
  },

  latency() {
    const L = S.latency || (backtest() && backtest().latency) || {};
    const rows = Object.keys(L.exchange_reaction_recv || {}).map(n => ({ n, r: L.exchange_reaction_recv[n] || {}, e: (L.exchange_reaction_exch || {})[n] || {}, lead: (L.leader_counts || {})[n] || 0 }));
    let h = `<div class="warnbox">Receipt-time lags = what this runner could act on (discovery + network). Exchange-time lags approximate price discovery but include venue clock offsets. They are never mixed.</div>`;
    h += `<div class="grid">${tile("Moves analysed", L.moves ?? 0)}
      ${tile("Polymarket 1st reaction (median)", nf((L.polymarket_first_reaction || {}).median, 0) + " ms", "P95 " + nf((L.polymarket_first_reaction || {}).p95, 0) + " · n=" + ((L.polymarket_first_reaction || {}).n || 0))}
      ${tile("Polymarket 80% reprice (median)", nf((L.polymarket_reprice80 || {}).median, 0) + " ms", "P99 " + nf((L.polymarket_reprice80 || {}).p99, 0))}
      ${tile("Chainlink same-direction update", nf((L.chainlink_same_dir || {}).median, 0) + " ms", "first update " + nf((L.chainlink_first_update || {}).median, 0) + " ms")}
      ${tile("Edge window (median)", nf((L.opportunity_window || {}).median, 0) + " ms", "time before executable edge vanished")}</div>`;
    h += `<div class="grid two">` + card("Exchange → exchange reaction (ms)", table([
      { label: "Venue", key: "n" }, { label: "Led moves", fmt: r => r.lead },
      { label: "Recv median", fmt: r => nf(r.r.median, 0) }, { label: "Recv P95", fmt: r => nf(r.r.p95, 0) }, { label: "Recv P99", fmt: r => nf(r.r.p99, 0) },
      { label: "Exch median", fmt: r => nf(r.e.median, 0) }, { label: "Exch P95", fmt: r => nf(r.e.p95, 0) }, { label: "n", fmt: r => r.r.n || 0 },
    ], rows)) + card("Price-discovery leaderboard (moves led)", '<div id="c-lead" class="chart"></div>') + `</div>`;
    h += `<div class="grid two">` + card("Polymarket first-reaction distribution (ms)", '<div id="c-hist" class="chart"></div>') +
      card("Polymarket reaction by market duration (ms)", table([{ label: "Duration", key: "k" }, { label: "Median", fmt: r => nf(r.median, 0) }, { label: "P95", fmt: r => nf(r.p95, 0) }, { label: "n", fmt: r => r.n }],
        Object.entries(L.pm_reaction_by_duration || {}).map(([k, x]) => ({ k, ...x })))) + `</div>`;
    h += `<div class="grid two">` + card("Reaction by volatility regime (ms)", table([{ label: "Regime", key: "k" }, { label: "Median", fmt: r => nf(r.median, 0) }, { label: "P95", fmt: r => nf(r.p95, 0) }, { label: "n", fmt: r => r.n }],
      Object.entries(L.pm_reaction_by_vol || {}).map(([k, x]) => ({ k, ...x })))) +
      card("Reaction by hour UTC (ms)", table([{ label: "Hour", key: "k" }, { label: "Median", fmt: r => nf(r.median, 0) }, { label: "P95", fmt: r => nf(r.p95, 0) }, { label: "n", fmt: r => r.n }],
        Object.entries(L.pm_reaction_by_hour || {}).map(([k, x]) => ({ k, ...x })))) + `</div>`;
    h += card("Timeline of recent BTC moves and feed reactions", '<div id="c-tl" class="chart" style="height:380px"></div><p class="note">Each row is one detected move (leader at 0 ms). Markers show when each venue, Chainlink and Polymarket reacted (receipt time).</p>');
    main.innerHTML = h;
    const lc = L.leader_counts || {};
    plot("c-lead", [{ type: "bar", x: Object.keys(lc), y: Object.values(lc), marker: { color: Object.keys(lc).map(n => VCOL[n] || C.s7) }, name: "moves led", hovertemplate: "%{x}: %{y}<extra></extra>" }], { showlegend: false, hovermode: "closest" });
    const hist = (L.polymarket_first_reaction || {}).hist;
    if (hist) {
      const mids = hist.edges.slice(0, -1).map((e, i) => (e + hist.edges[i + 1]) / 2);
      plot("c-hist", [{ type: "bar", x: mids, y: hist.counts, marker: { color: C.s1 }, name: "moves", hovertemplate: "%{x:.0f} ms: %{y}<extra></extra>" }], { showlegend: false, bargap: 0.05, hovermode: "closest", xaxis: { title: { text: "ms" }, gridcolor: C.grid } });
    } else plot("c-hist", []);
    const rec = (L.recent || []).slice(-25);
    const tr = {};
    const add = (name, color, sym, x, y, txt) => { (tr[name] = tr[name] || { type: "scatter", mode: "markers", name, x: [], y: [], text: [], marker: { color, size: 9, symbol: sym, line: { color: C.surface, width: 2 } }, hovertemplate: "%{text}: %{x:.0f} ms<extra></extra>" }); tr[name].x.push(x); tr[name].y.push(y); tr[name].text.push(txt); };
    rec.forEach((m, i) => {
      const y = `#${m.id} ${m.direction > 0 ? "▲" : "▼"} ${m.leader}`;
      add(m.leader === undefined ? "leader" : "leader (0 ms)", C.text, "diamond", 0, y, "leader " + m.leader);
      Object.entries(m.reactions || {}).forEach(([v, r]) => add(v, VCOL[v] || C.s7, "circle", 1000 * r.recv_lag, y, v));
      if (m.chainlink && m.chainlink.same_dir_recv_lag != null) add("chainlink", VCOL.chainlink, "square", 1000 * m.chainlink.same_dir_recv_lag, y, "chainlink");
      Object.values(m.polymarket || {}).forEach(p => { if (p.first_reaction_lag != null) add("polymarket", C.s7, "triangle-up", 1000 * p.first_reaction_lag, y, "polymarket " + p.duration); });
    });
    plot("c-tl", Object.values(tr), { hovermode: "closest", margin: { l: 150, r: 16, t: 10, b: 40 }, xaxis: { title: { text: "ms after first detection" }, gridcolor: C.grid }, yaxis: { gridcolor: C.grid, type: "category" } });
  },

  strategies() {
    const src = sessionStorage.getItem("src") || "live";
    const data = src === "backtest" ? ((backtest() || {}).strategies || {}) : strategies();
    let h = `<div class="controls"><label class="f">Source<select id="src"><option value="live">Live paper trading</option><option value="backtest">Latest backtest</option></select></label>
      ${src === "backtest" && backtest() ? `<span class="note">fidelity: <b>${esc(backtest().fidelity)}</b> · dataset ${esc(backtest().dataset || "")}</span>` : ""}</div>`;
    if (src === "backtest" && backtest() && backtest().disclosure) h += `<div class="warnbox">${esc(backtest().disclosure)}</div>`;
    const panel = n => {
      const m = (data[n] || {}).metrics || {};
      return card(`<span class="sw" style="background:${SCOL[n]}"></span>${SNAME[n]}`, `<div class="grid">
        ${tile("Entries", m.total_trades ?? 0)}${tile("Win rate", m.win_rate != null ? pct(100 * m.win_rate, 1) : "—")}
        ${tile("Net PnL", usd(m.net_profit), "", sign(m.net_profit))}${tile("ROI", pct(m.net_roi_pct), "", sign(m.net_roi_pct))}
        ${tile("Avg PnL / trade", usd(m.avg_pnl_per_trade, 3))}${tile("Avg hold", nf(m.avg_holding_s, 1) + "s")}
        ${tile("Max drawdown", pct(m.max_drawdown_pct))}${tile("Fees paid", usd(m.fees_paid))}
        ${tile("Profit factor", nf(m.profit_factor))}${tile("Latency / momentum PnL", usd(m.latency_pnl) + " / " + usd(m.momentum_pnl))}
      </div>`, "h2");
    };
    h += `<div class="grid two">${panel("pure_latency")}${panel("latency_momentum")}</div>`;
    h += `<div class="grid two">${card("Cumulative equity (USD)", '<div id="c-eq" class="chart"></div>')}${card("Drawdown (%)", '<div id="c-dd" class="chart"></div>')}</div>`;
    main.innerHTML = h;
    $("#src").value = src; $("#src").onchange = e => { sessionStorage.setItem("src", e.target.value); route(); };
    const names = Object.keys(data).filter(n => SCOL[n] && data[n].equity_curve);
    plot("c-eq", names.map(n => line(SNAME[n], data[n].equity_curve, SCOL[n], { line: { color: SCOL[n], width: 2, shape: "hv" } })));
    plot("c-dd", names.map(n => line(SNAME[n], data[n].drawdown || [], SCOL[n], { line: { color: SCOL[n], width: 2, shape: "hv" } })));
  },

  paper() {
    const st = strategies();
    const pos = Object.entries(st).flatMap(([n, v]) => (v.positions || []).map(p => ({ ...p, strategy: n })));
    const orders = Object.entries(st).flatMap(([n, v]) => [...(v.open_orders || []), ...(v.order_history || [])].map(o => ({ ...o, strategy: n }))).sort((a, b) => b.created_ts - a.created_ts).slice(0, 300);
    const trades = Object.values(st).flatMap(v => v.trades || []).sort((a, b) => b.exit_ts - a.exit_ts);
    const sigs = Object.values(st).flatMap(v => v.signals || []).sort((a, b) => b.ts - a.ts).slice(0, 300);
    main.innerHTML = card("Open positions", table([
      { label: "Strategy", fmt: r => SNAME[r.strategy] || r.strategy }, { label: "Market", fmt: r => esc(r.slug) }, { label: "Outcome", key: "outcome" },
      { label: "Shares", fmt: r => nf(r.shares) }, { label: "Entry", fmt: r => nf(r.avg_price, 3) }, { label: "Exec. bid", fmt: r => nf(r.mark, 3) },
      { label: "Unrealized", fmt: r => usd(r.unrealized), cls: r => sign(r.unrealized) }, { label: "Entry fair", fmt: r => nf(r.entry_fair, 3) },
      { label: "Entry reason", fmt: r => esc(r.entry_reason) }, { label: "Status", key: "status" },
    ], pos)) + `<p class="note">Exit conditions: repricing capture, profit target, stop-loss, trailing stop (momentum), momentum deterioration/reversal, signal reversal, liquidity, max hold, expiry protection, risk kill switch.</p>` +
      card("Order history (paper)", table([
        { label: "Time", fmt: r => ts(r.created_ts) }, { label: "Strategy", fmt: r => SNAME[r.strategy] || r.strategy }, { label: "Side", key: "side" },
        { label: "Outcome", key: "outcome" }, { label: "Type", key: "otype" }, { label: "Shares", fmt: r => nf(r.shares) }, { label: "Filled", fmt: r => nf(r.filled) },
        { label: "Avg px", fmt: r => nf(r.avg_price, 3) }, { label: "Fees", fmt: r => usd(r.fees, 4) }, { label: "Status", key: "status" },
        { label: "Reason", fmt: r => esc(r.reject_reason || r.reason) },
      ], orders)) + `<div style="height:12px"></div>` +
      card("Closed trades", table([
        { label: "Exit", fmt: r => ts(r.exit_ts) }, { label: "Strategy", fmt: r => SNAME[r.strategy] || r.strategy }, { label: "Market", fmt: r => esc(r.slug) },
        { label: "Outcome", key: "outcome" }, { label: "Shares", fmt: r => nf(r.shares) }, { label: "Entry", fmt: r => nf(r.entry_price, 3) }, { label: "Exit px", fmt: r => nf(r.exit_price, 3) },
        { label: "PnL", fmt: r => usd(r.pnl, 3), cls: r => sign(r.pnl) }, { label: "Hold", fmt: r => nf(r.hold_s, 1) + "s" }, { label: "Exit reason", key: "exit_reason" },
      ], trades)) + `<div style="height:12px"></div>` +
      card("Signals (entered and rejected, with reason)", table([
        { label: "Time", fmt: r => ts(r.ts) }, { label: "Strategy", fmt: r => SNAME[r.strategy] || r.strategy }, { label: "Market", fmt: r => esc((r.slug || "").slice(-16)) },
        { label: "Dir", fmt: r => r.direction > 0 ? "▲" : "▼" }, { label: "Leader", key: "leader" }, { label: "Move bps", fmt: r => nf(r.leader_ret_bps, 1) },
        { label: "Fair", fmt: r => nf(r.fair, 3) }, { label: "Ask", fmt: r => nf(r.ask, 3) }, { label: "Net edge", fmt: r => nf(r.net_edge, 3), cls: r => sign(r.net_edge) },
        { label: "Outcome", fmt: r => esc(r.outcome) },
      ], sigs));
  },

  research() {
    const R = (S.research || {}), cov = R.coverage || {}, opt = R.optimization, rep = R.report || {}, bt = R.backtest;
    const repo = (S.repo || "").trim();
    const wf = repo ? `https://github.com/${repo}/actions/workflows/main.yml` : "#";
    let h = `<div class="warnbox">This page is static: it cannot run code. Use the form to build a run, then launch it from GitHub Actions (workflow_dispatch) or run the shown command locally / in the Streamlit app.</div>`;
    h += card("Launch a research run", `<div class="controls">
      <label class="f">Action<select id="r-act"><option>BACKTEST</option><option>RESEARCH</option><option>DATA_COLLECTION</option></select></label>
      <label class="f">Source<select id="r-src"><option>recorded</option><option>approximate</option></select></label>
      <label class="f">Market duration<select id="r-dur"><option>5m</option><option selected>15m</option><option>1h</option></select></label>
      <label class="f">Start<input type="date" id="r-start"></label><label class="f">End<input type="date" id="r-end"></label>
      <label class="f">Strategy<select id="r-st"><option value="">both</option><option>pure_latency</option><option>latency_momentum</option></select></label>
      <label class="f">Folds<input id="r-folds" type="number" value="4" min="2" max="12" style="width:70px"></label>
      <label class="f">Samples<input id="r-samp" type="number" value="30" min="1" max="500" style="width:80px"></label>
      <a class="btn" id="r-go" target="_blank" rel="noopener" href="${wf}">Open GitHub Actions ↗</a></div><pre id="r-cmd"></pre>`);
    h += `<div class="grid two">` + card("Historical coverage", cov.coverage ? table([{ label: "Dataset", key: "dataset" }, { label: "Files", key: "files" }, { label: "Rows", fmt: r => nf(r.rows, 0) }, { label: "From", key: "first" }, { label: "To", key: "last" }], cov.coverage) +
      `<ul class="note">${(cov.limitations || []).map(l => `<li>${esc(l)}</li>`).join("")}</ul>` : empty("No data collected yet."));
    h += card("Walk-forward optimisation (out-of-sample)", opt ? Object.entries(opt.results || {}).map(([n, x]) =>
      `<h2><span class="sw" style="background:${SCOL[n]}"></span>${SNAME[n]}</h2><p><b>${esc(x.oos.verdict)}</b></p>` + table([
        { label: "Fold", key: "fold" }, { label: "Train trades", fmt: r => r.train ? r.train.total_trades : "—" }, { label: "Train net", fmt: r => r.train ? usd(r.train.net_profit) : "—" },
        { label: "Test trades", fmt: r => r.test ? r.test.total_trades : "—" }, { label: "Test net", fmt: r => r.test ? usd(r.test.net_profit) : "—", cls: r => r.test ? sign(r.test.net_profit) : "" },
        { label: "Selected params", fmt: r => esc(r.selected ? JSON.stringify(r.selected) : r.reason) }], x.walk_forward)).join("") + `<p class="note">dataset ${esc(opt.dataset)} · fidelity ${esc(opt.fidelity)}</p>` : empty("No optimisation run yet.")) + `</div>`;
    h += card("Research questions", rep.moves ? researchQA(rep) : empty("No research report yet."));
    h += `<div style="height:12px"></div>` + card("Experiment registry", `<div class="controls"><input id="x-filter" placeholder="filter (strategy, split, study…)"><button class="ghost" id="x-csv">Export CSV</button></div><div id="x-tab"></div>`);
    if (bt) h += `<div style="height:12px"></div>` + card("Latest backtest", `<p class="note">fidelity <b>${esc(bt.fidelity)}</b> · ${nf(bt.events, 0)} events · ${ts(bt.t_first)} → ${ts(bt.t_last)}</p>` + (bt.disclosure ? `<div class="warnbox">${esc(bt.disclosure)}</div>` : "") +
      table([{ label: "Strategy", fmt: r => SNAME[r.n] || r.n }, { label: "Trades", fmt: r => r.m.total_trades }, { label: "Net", fmt: r => usd(r.m.net_profit), cls: r => sign(r.m.net_profit) }, { label: "ROI", fmt: r => pct(r.m.net_roi_pct) }, { label: "Win rate", fmt: r => r.m.win_rate != null ? pct(100 * r.m.win_rate, 1) : "—" }, { label: "PF", fmt: r => nf(r.m.profit_factor) }, { label: "Max DD", fmt: r => pct(r.m.max_drawdown_pct) }, { label: "Fees", fmt: r => usd(r.m.fees_paid) }, { label: "Mean PnL 95% CI", fmt: r => r.m.pnl_mean_ci95 ? r.m.pnl_mean_ci95.map(x => nf(x, 3)).join(" … ") : "n<10" }],
        Object.entries(bt.strategies || {}).map(([n, x]) => ({ n, m: x.metrics || {} }))));
    main.innerHTML = h;
    const exps = (R.experiments || []).slice().reverse();
    const rx = () => { const q = $("#x-filter").value.toLowerCase(); const rows = exps.filter(e => !q || JSON.stringify(e).toLowerCase().includes(q)).slice(0, 300);
      $("#x-tab").innerHTML = table([{ label: "Time", fmt: r => ts(r.ts) }, { label: "Study", key: "study" }, { label: "Strategy", key: "strategy" }, { label: "Split", key: "split" }, { label: "Fidelity", key: "fidelity" }, { label: "Trades", key: "total_trades" }, { label: "Net", fmt: r => usd(r.net_profit), cls: r => sign(r.net_profit) }, { label: "Win", fmt: r => r.win_rate != null ? pct(100 * r.win_rate, 1) : "—" }, { label: "Max DD", fmt: r => pct(r.max_drawdown_pct) }, { label: "Params", fmt: r => esc(JSON.stringify(r.params)).slice(0, 120) }], rows); };
    $("#x-filter").oninput = rx; rx();
    $("#x-csv").onclick = () => downloadCSV("experiments.csv", exps.map(e => ({ ...e, params: JSON.stringify(e.params) })));
    const upd = () => { const a = $("#r-act").value, src = $("#r-src").value, d = $("#r-dur").value, s0 = $("#r-start").value, s1 = $("#r-end").value, st = $("#r-st").value;
      const cmd = a === "DATA_COLLECTION" ? `btcpm collect --start ${s0 || "YYYY-MM-DD"} --end ${s1 || "YYYY-MM-DD"} --durations ${d}` :
        `btcpm ${a === "BACKTEST" ? "backtest" : "research"} --source ${src}` + (src === "approximate" ? ` --start ${s0 || "YYYY-MM-DD"} --end ${s1 || "YYYY-MM-DD"} --duration ${d}` : "") + (st ? ` --strategies ${st}` : "") + (a === "RESEARCH" ? ` --folds ${$("#r-folds").value} --samples ${$("#r-samp").value}` : "");
      $("#r-cmd").textContent = `# GitHub Actions → "BTC paper system" → Run workflow: action=${a}, source=${src}, start=${s0}, end=${s1}, market_duration=${d}\n# or locally:\n${cmd}`; };
    main.querySelectorAll("#r-act,#r-src,#r-dur,#r-start,#r-end,#r-st,#r-folds,#r-samp").forEach(el => el.oninput = upd); upd();
  },

  risk() {
    const cfg = (S.config && S.config.risk) || {};
    const F = [["initial_capital", "Starting capital (USD)", 1, 1e7, [100, 250, 500, 1000, 2500, 5000]], ["max_risk_per_trade_pct", "Risk per trade (%)", 0.01, 100], ["max_simultaneous_positions", "Max simultaneous positions", 1, 50],
      ["max_daily_loss_pct", "Max daily loss (%)", 0.1, 100], ["max_drawdown_pct", "Max drawdown (%)", 0.1, 100], ["max_position_usd", "Max position size (USD)", 1, 1e6],
      ["max_exposure_per_market_usd", "Max exposure per market (USD)", 1, 1e6], ["min_expected_net_edge", "Min expected net edge (per share)", 0, 0.99], ["max_holding_s", "Max holding duration (s)", 1, 86400],
      ["max_spread", "Max Polymarket spread", 0.001, 0.99], ["min_book_liquidity_usd", "Min book liquidity (USD)", 0, 1e6], ["max_feed_staleness_s", "Max feed staleness (s)", 0.5, 120], ["min_healthy_exchanges", "Min healthy exchanges", 1, 5]];
    const kills = Object.entries(strategies()).map(([n, v]) => ({ n, ...(v.kill || {}) }));
    main.innerHTML = `<div class="warnbox">Changes here produce a validated <code>config/risk.yaml</code>. Commit it to the repository (or use the Streamlit app, which writes it directly). The hosted dashboard cannot change a running session.</div>` +
      card("Kill switches", table([{ label: "Strategy", fmt: r => SNAME[r.n] || r.n }, { label: "State", fmt: r => r.tripped ? status("critical", "tripped") : status("good", "armed") }, { label: "Reason", fmt: r => esc(r.reason) }, { label: "Since", fmt: r => ts(r.since) }], kills)) +
      `<div style="height:12px"></div>` + card("Risk parameters", `<div class="grid">${F.map(([k, l, lo, hi, presets]) => `<label class="f">${l}<input data-k="${k}" type="number" step="any" min="${lo}" max="${hi}" value="${cfg[k] ?? ""}">${presets ? `<span>${presets.map(p => `<button class="ghost" data-preset="${p}" style="padding:2px 6px;margin:2px">$${p}</button>`).join("")}</span>` : ""}</label>`).join("")}</div>
        <div id="risk-err" class="note"></div><pre id="risk-yaml"></pre><button id="risk-dl">Download risk.yaml</button>`);
    const gen = () => { const errs = [], out = {};
      main.querySelectorAll("input[data-k]").forEach(i => { const v = parseFloat(i.value), lo = +i.min, hi = +i.max; const bad = Number.isNaN(v) || v < lo || v > hi; i.classList.toggle("invalid", bad); if (bad) errs.push(`${i.dataset.k} must be in [${lo}, ${hi}]`); out[i.dataset.k] = i.dataset.k.match(/positions|exchanges/) ? Math.round(v) : v; });
      if (out.max_exposure_per_market_usd < out.max_position_usd) errs.push("max exposure per market must be ≥ max position size");
      $("#risk-err").innerHTML = errs.length ? `<span class="st-critical status">${errs.map(esc).join("; ")}</span>` : `<span class="status st-good">valid</span>`;
      $("#risk-yaml").textContent = Object.entries(out).map(([k, v]) => `${k}: ${v}`).join("\n") + "\n"; $("#risk-dl").disabled = errs.length > 0; };
    main.querySelectorAll("input[data-k]").forEach(i => i.oninput = gen);
    main.querySelectorAll("[data-preset]").forEach(b => b.onclick = () => { main.querySelector('input[data-k="initial_capital"]').value = b.dataset.preset; gen(); });
    $("#risk-dl").onclick = () => download("risk.yaml", $("#risk-yaml").textContent, "text/yaml"); gen();
  },

  analytics() {
    const src = sessionStorage.getItem("asrc") || "live";
    const data = src === "backtest" ? ((backtest() || {}).strategies || {}) : strategies();
    const filt = sessionStorage.getItem("astrat") || "";
    const trades = Object.entries(data).filter(([n]) => SCOL[n] && (!filt || n === filt)).flatMap(([n, v]) => (v.trades || []).map(t => ({ ...t, strategy: t.strategy || n })));
    main.innerHTML = `<div class="controls"><label class="f">Source<select id="a-src"><option value="live">Live paper trading</option><option value="backtest">Latest backtest</option></select></label>
      <label class="f">Strategy<select id="a-st"><option value="">all</option>${Object.keys(SNAME).map(n => `<option value="${n}">${SNAME[n]}</option>`).join("")}</select></label>
      <button class="ghost" id="a-csv">Export trades CSV</button></div>` +
      (trades.length ? "" : empty("No trades for this selection.")) +
      `<div class="grid two">${card("Profit distribution per trade (USD)", '<div id="a-dist" class="chart"></div>')}${card("Cumulative PnL by trade", '<div id="a-cum" class="chart"></div>')}</div>
       <div class="grid two">${card("PnL by market duration", '<div id="a-dur" class="chart"></div>')}${card("PnL by volatility regime", '<div id="a-vol" class="chart"></div>')}</div>
       <div class="grid two">${card("Exit method comparison (PnL)", '<div id="a-exit" class="chart"></div>')}${card("PnL by entry signal leader", '<div id="a-lead" class="chart"></div>')}</div>` +
      card("Trade-by-trade", table([{ label: "Exit", fmt: r => ts(r.exit_ts) }, { label: "Strategy", fmt: r => SNAME[r.strategy] || r.strategy }, { label: "Dur", key: "duration" }, { label: "Outcome", key: "outcome" }, { label: "Entry", fmt: r => nf(r.entry_price, 3) }, { label: "Exit", fmt: r => nf(r.exit_price, 3) }, { label: "Shares", fmt: r => nf(r.shares) }, { label: "PnL", fmt: r => usd(r.pnl, 3), cls: r => sign(r.pnl) }, { label: "Latency PnL", fmt: r => usd(r.latency_pnl, 3) }, { label: "Momentum PnL", fmt: r => usd(r.momentum_pnl, 3) }, { label: "Fees", fmt: r => usd(r.fees, 3) }, { label: "Exit reason", key: "exit_reason" }, { label: "Regime", key: "vol_regime" }], trades.slice().reverse()));
    $("#a-src").value = src; $("#a-st").value = filt;
    $("#a-src").onchange = e => { sessionStorage.setItem("asrc", e.target.value); route(); };
    $("#a-st").onchange = e => { sessionStorage.setItem("astrat", e.target.value); route(); };
    $("#a-csv").onclick = () => downloadCSV("trades.csv", trades);
    if (!trades.length) return;
    const by = Object.keys(SCOL).filter(n => trades.some(t => t.strategy === n));
    plot("a-dist", by.map(n => ({ type: "histogram", name: SNAME[n], x: trades.filter(t => t.strategy === n).map(t => t.pnl), marker: { color: SCOL[n], line: { color: C.surface, width: 1 } }, opacity: 0.85 })), { barmode: "overlay", hovermode: "closest" });
    plot("a-cum", by.map(n => { let c = 0; const ts_ = trades.filter(t => t.strategy === n).sort((a, b) => a.exit_ts - b.exit_ts); return { type: "scatter", mode: "lines", name: SNAME[n], x: ts_.map((_, i) => i + 1), y: ts_.map(t => (c += t.pnl)), line: { color: SCOL[n], width: 2, shape: "hv" } }; }), { xaxis: { title: { text: "trade #" }, gridcolor: C.grid } });
    const grp = (id, key) => { const keys = [...new Set(trades.map(t => String(t[key])))].sort();
      plot(id, by.map(n => ({ type: "bar", name: SNAME[n], x: keys, y: keys.map(k => trades.filter(t => t.strategy === n && String(t[key]) === k).reduce((s, t) => s + t.pnl, 0)), marker: { color: SCOL[n] } })), { barmode: "group", bargap: 0.25, hovermode: "closest" }); };
    grp("a-dur", "duration"); grp("a-vol", "vol_regime"); grp("a-exit", "exit_reason"); grp("a-lead", "leader");
  },
};

function researchQA(rep) {
  const m = rep.moves || {}, b = rep.backtest_questions || {}, pd = rep.price_discovery, cl = rep.chainlink;
  const j = x => `<pre>${esc(JSON.stringify(x, (k, v) => k === "hist" ? undefined : v, 1))}</pre>`;
  const qa = [
    ["Q1/Q3 Which venue gives the earliest useful signal / best confirmation?", pd ? j({ exchange_time: pd.exchange_time.net_lead_ms, receipt_time: pd.receipt_time.net_lead_ms, note: pd.note }) : "Needs recorded sessions."],
    ["Q2 Move size vs opportunity", j(m.q2_move_size_vs_edge)], ["Q4 Polymarket repricing time (ms)", j({ first: m.q4_polymarket_first_reaction_ms, reprice80: m.q4_polymarket_reprice80_ms })],
    ["Q5 Chainlink before Polymarket (share, n)", j(m.q5_chainlink_before_polymarket_share)], ["Chainlink tracking lag vs exchanges", cl ? j(cl) : "Needs recorded sessions."],
    ["Q6 By market duration", j(m.q6_by_duration)], ["Q7 By time to expiry", j(m.q7_by_time_to_expiry)],
    ["Q8/Q9 Volume & order-book imbalance predictiveness", j(m.q8_q9_feature_predictiveness)], ["Q10 Momentum vs pure latency", j(b.q10_momentum_vs_pure)],
    ["Q11 Exit methods", j(b.q11_exit_methods)], ["Q12 False-signal rate", j(m.q12_false_signal_rate)],
    ["Q13 Repriced before simulated execution", j(m.q13_repriced_before_execution)], ["Q14 Costs", j(b.q14_costs)],
  ];
  return `<p class="note">dataset ${esc(rep.dataset)} · fidelity <b>${esc(rep.fidelity)}</b> · ${ts(rep.generated_at)}</p>` + qa.map(([q, a]) => `<details><summary>${esc(q)}</summary>${a}</details>`).join("");
}

function download(name, text, type = "text/csv") { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; a.click(); }
function downloadCSV(name, rows) {
  const keys = [...new Set(rows.flatMap(r => Object.keys(r)))];
  const q = v => { v = v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };
  download(name, [keys.join(","), ...rows.map(r => keys.map(k => q(r[k])).join(","))].join("\n"));
}

function route() {
  const p = (location.hash || "#overview").slice(1);
  document.querySelectorAll(".tabs a").forEach(a => a.classList.toggle("active", a.getAttribute("href") === "#" + p));
  if (!S) { main.innerHTML = empty("No snapshot published yet. Run the workflow (START or BACKTEST) and the dashboard job."); return; }
  (pages[p] || pages.overview)();
}

function header() {
  if (!S) return;
  const live = S.session && S.session.running;
  $("#status-badge").innerHTML = live ? status("good", "session running") : status("warning", "no live session");
  $("#subtitle").textContent = `snapshot ${ts(S.generated_at || S.published_at)}` + (S.session ? ` · session started ${ts(S.session.started)}` + (S.session.stop_reason ? ` · stopped: ${S.session.stop_reason}` : "") : "");
  $("#published").textContent = "Published " + ts(S.published_at);
}

async function refresh() {
  if (location.protocol === "file:") return;  // offline artifact: embedded snapshot.js only
  try { const r = await fetch("data/snapshot.json?t=" + Date.now(), { cache: "no-store" }); if (r.ok) { S = await r.json(); header(); route(); } } catch (e) { /* file:// or offline: keep embedded snapshot */ }
}
window.addEventListener("hashchange", route);
header(); route();
refresh();
setInterval(refresh, 60000);
