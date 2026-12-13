"""Historical data collector with checkpointing, resume, dedup, validation and coverage.

Sources (all public, free):
* Binance tick trades   : data.binance.vision daily aggTrades zips (tick-level, exchange ts)
* Coinbase tick trades  : REST /products/BTC-USD/trades (cursor pagination, newest first)
* Candles, all 5 venues : REST klines (1m/5m/15m/1h; Binance also 1s)
* Sub-minute bars       : resampled from tick trades (1s/5s/15s/30s)
* Polymarket            : Gamma metadata + official outcomes per BTC Up/Down window,
                          CLOB /prices-history per outcome token (as fine as the API returns)
Known limitations (recorded in the coverage report, never papered over):
* No public historical Polymarket ORDER BOOK -> backtests on this data are "approximate".
* No public historical Chainlink Data Streams values -> Chainlink history exists only from
  this system's own live recordings (RTDS); approximate backtests use a labelled proxy.
* Kraken OHLC returns only the most recent 720 candles; OKX history depth is limited.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd
import pyarrow.parquet as pq

from ..config import Settings
from ..exchanges import MODULES
from ..feeds.timestamp_manager import parse_iso
from ..polymarket.client import PolymarketREST
from ..polymarket.market_discovery import MarketDiscovery
from ..storage.parquet_store import write_parquet
from ..storage.state_manager import atomic_write_json, read_json

log = logging.getLogger(__name__)

LIMITATIONS = [
    "No public historical Polymarket order-book depth: backtests on collected history are APPROXIMATE (synthetic book = disclosed assumption).",
    "No public historical Chainlink Data Streams values: Chainlink history comes only from this system's live RTDS recordings.",
    "Kraken OHLC REST returns only the most recent 720 candles; OKX candle history depth is limited.",
    "Polymarket /prices-history granularity is whatever the API returns for the requested fidelity (1 minute requested).",
]


def days_between(start: str, end: str) -> list[str]:
    d0 = datetime.fromisoformat(start).date()
    d1 = datetime.fromisoformat(end).date()
    return [(d0 + timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]


def _day_bounds(day: str) -> tuple[float, float]:
    t0 = datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()
    return t0, t0 + 86400


def resample_ticks(df: pd.DataFrame, rule_s: int) -> pd.DataFrame:
    x = df.copy()
    x["bucket"] = (x["exch_ts"] // rule_s) * rule_s
    signed = x["qty"].where(x["side"] == "buy", -x["qty"])
    x["signed"] = signed
    g = x.groupby("bucket")
    out = pd.DataFrame({"open": g["price"].first(), "high": g["price"].max(), "low": g["price"].min(),
                        "close": g["price"].last(), "volume": g["qty"].sum(), "signed_volume": g["signed"].sum(),
                        "trades": g["price"].count()}).reset_index().rename(columns={"bucket": "ts"})
    return out


def validate_ticks(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"rows": 0}
    ts = df["exch_ts"].to_numpy()
    gaps = (ts[1:] - ts[:-1]) if len(ts) > 1 else []
    return {"rows": int(len(df)), "non_monotonic": int((pd.Series(ts).diff() < 0).sum()),
            "max_gap_s": float(max(gaps)) if len(gaps) else 0.0, "bad_price": int((df["price"] <= 0).sum()),
            "duplicates": int(df.duplicated(subset=["trade_id"]).sum()) if "trade_id" in df else 0}


class HistoricalCollector:
    def __init__(self, settings: Settings, root: Path | None = None) -> None:
        self.s = settings
        self.root = Path(root or settings.data_path / "historical")
        self.ckpt_path = self.root / "_checkpoints.json"
        self.ckpt: dict = read_json(self.ckpt_path, {}) or {}
        self.report: dict = {"tasks": [], "errors": []}

    def _done(self, key: str) -> bool:
        return self.ckpt.get(key, {}).get("status") == "done"

    def _mark(self, key: str, **info) -> None:
        self.ckpt[key] = {"status": "done", "at": time.time(), **info}
        atomic_write_json(self.ckpt_path, self.ckpt)
        self.report["tasks"].append({"key": key, **info})

    # ---- exchange ticks ----------------------------------------------------------------
    async def binance_ticks(self, client: httpx.AsyncClient, day: str) -> None:
        key = f"ticks/binance/{day}"
        if self._done(key):
            return
        mod = MODULES["binance"]
        df = await mod.daily_aggtrades(client, self.s.exchanges["binance"].symbol, day)
        if df is None:
            self.report["errors"].append({"key": key, "error": "not published (yet) on data.binance.vision"})
            return
        df = df.drop_duplicates("trade_id").sort_values("exch_ts")
        write_parquet(df, self.root / "ticks" / "binance" / f"{day}.parquet")
        for r in (1, 5, 15, 30):
            write_parquet(resample_ticks(df, r), self.root / "bars" / "binance" / f"{r}s" / f"{day}.parquet")
        self._mark(key, **validate_ticks(df))

    async def coinbase_ticks(self, client: httpx.AsyncClient, day: str, max_pages: int = 3000) -> None:
        key = f"ticks/coinbase/{day}"
        if self._done(key):
            return
        t0, t1 = _day_bounds(day)
        bases = self.s.exchanges["coinbase"].rest_urls
        sym = self.s.exchanges["coinbase"].symbol
        rows, after, pages = [], None, 0
        # Coinbase returns newest first; paginate backwards until before t0.
        while pages < max_pages:
            params = {"limit": 1000}
            if after:
                params["after"] = after
            r = await client.get(f"{bases[0]}/products/{sym}/trades", params=params, timeout=20)
            if r.status_code == 429:
                await asyncio.sleep(1.0)
                continue
            r.raise_for_status()
            data = r.json()
            if not data:
                break
            for d in data:
                ts = parse_iso(d["time"])
                if t0 <= ts < t1:
                    # Coinbase Exchange `side` is the MAKER side; aggressor is the opposite.
                    rows.append((ts, float(d["price"]), float(d["size"]), "buy" if d["side"] == "sell" else "sell", int(d["trade_id"])))
            oldest = parse_iso(data[-1]["time"])
            after = r.headers.get("cb-after")
            pages += 1
            if oldest < t0 or not after:
                break
            await asyncio.sleep(0.12)
        if pages >= max_pages:
            self.report["errors"].append({"key": key, "error": f"stopped after {max_pages} pages (partial day)"})
        if not rows:
            self.report["errors"].append({"key": key, "error": "no trades in range (REST only reaches recent history)"})
            return
        df = pd.DataFrame(rows, columns=["exch_ts", "price", "qty", "side", "trade_id"])
        df["source"] = "coinbase"
        df = df.drop_duplicates("trade_id").sort_values("exch_ts")
        write_parquet(df, self.root / "ticks" / "coinbase" / f"{day}.parquet")
        self._mark(key, partial=pages >= max_pages, **validate_ticks(df))

    # ---- candles ---------------------------------------------------------------------
    async def klines(self, client: httpx.AsyncClient, exchange: str, day: str, interval_s: int) -> None:
        key = f"klines/{exchange}/{interval_s}/{day}"
        if self._done(key):
            return
        t0, t1 = _day_bounds(day)
        cfg = self.s.exchanges[exchange]
        try:
            df = await MODULES[exchange].klines(client, cfg.rest_urls, cfg.symbol, t0, t1, interval_s)
        except Exception as e:
            self.report["errors"].append({"key": key, "error": str(e)[:300]})
            return
        if df.empty:
            self.report["errors"].append({"key": key, "error": "empty"})
            return
        write_parquet(df, self.root / "klines" / exchange / f"{interval_s}s" / f"{day}.parquet")
        expected = 86400 // interval_s
        self._mark(key, rows=len(df), expected=expected, missing=max(0, expected - len(df)))

    # ---- polymarket ------------------------------------------------------------------------
    async def polymarket(self, client: httpx.AsyncClient, duration: str, day: str) -> None:
        key = f"polymarket/{duration}/{day}"
        if self._done(key):
            return
        t0, t1 = _day_bounds(day)
        t1 = min(t1, time.time() - 600)
        disc = MarketDiscovery(self.s.polymarket.gamma_url, [duration])
        rest = PolymarketREST(self.s.polymarket.clob_url, self.s.polymarket.gamma_url)
        metas, prices = [], []
        for slug, s, e in disc.historical_windows(duration, t0, t1):
            try:
                m = await disc.fetch(client, duration, slug, s, e)
            except Exception as ex:
                self.report["errors"].append({"key": slug, "error": str(ex)[:200]})
                continue
            if not m.found:
                continue
            metas.append(m.to_dict())
            for tok, oc in ((m.up_token, "Up"), (m.down_token, "Down")):
                try:
                    h = await rest.prices_history(client, tok, s - 60, e + 60, 1)
                except Exception as ex:
                    self.report["errors"].append({"key": f"{slug}/{oc}", "error": str(ex)[:200]})
                    continue
                prices += [(slug, tok, oc, float(x["t"]), float(x["p"])) for x in h]
            await asyncio.sleep(0.05)
        if not metas:
            self.report["errors"].append({"key": key, "error": "no markets found"})
            return
        mdf = pd.DataFrame(metas)
        mdf["extra"] = mdf["extra"].map(json.dumps)
        write_parquet(mdf, self.root / "polymarket" / "markets" / duration / f"{day}.parquet")
        pdf = pd.DataFrame(prices, columns=["slug", "token", "outcome", "t", "p"]).drop_duplicates(["token", "t"])
        write_parquet(pdf, self.root / "polymarket" / "prices" / duration / f"{day}.parquet")
        resolved = int(mdf["outcome"].notna().sum())
        self._mark(key, markets=len(mdf), resolved=resolved, price_points=len(pdf),
                   median_points_per_token=float(pdf.groupby("token").size().median()) if len(pdf) else 0)

    # ---- orchestration ---------------------------------------------------------------------
    async def run(self, start: str, end: str, durations: list[str] | None = None, ticks: bool = True,
                  candle_intervals: tuple[int, ...] = (60, 300, 900, 3600), coinbase_ticks: bool = True) -> dict:
        durations = durations or self.s.polymarket.durations
        async with httpx.AsyncClient(headers={"User-Agent": "btcpm-research/1.0"}) as client:
            for day in days_between(start, end):
                if ticks:
                    await self._safe(self.binance_ticks(client, day), f"binance ticks {day}")
                    if coinbase_ticks:
                        await self._safe(self.coinbase_ticks(client, day), f"coinbase ticks {day}")
                for ex in self.s.exchanges:
                    for iv in candle_intervals:
                        await self._safe(self.klines(client, ex, day, iv), f"klines {ex} {iv} {day}")
                for d in durations:
                    await self._safe(self.polymarket(client, d, day), f"polymarket {d} {day}")
        rep = self.coverage_report()
        atomic_write_json(self.root / "coverage_report.json", rep)
        return rep

    async def _safe(self, coro, label: str) -> None:
        try:
            await coro
        except Exception as e:
            log.warning("collector %s failed: %s", label, e)
            self.report["errors"].append({"key": label, "error": f"{type(e).__name__}: {e}"[:300]})

    def coverage_report(self) -> dict:
        cov = []
        for sub in ("ticks", "bars", "klines", "polymarket"):
            base = self.root / sub
            if base.exists():
                for d in sorted(p for p in base.rglob("*") if p.is_dir() and any(p.glob("*.parquet"))):
                    files = sorted(d.glob("*.parquet"))
                    rows = sum(pq.ParquetFile(f).metadata.num_rows for f in files)
                    cov.append({"dataset": str(d.relative_to(self.root)), "files": len(files), "rows": int(rows),
                                "first": files[0].stem, "last": files[-1].stem})
        return {"generated_at": time.time(), "coverage": cov, "errors": self.report["errors"][-200:],
                "tasks_this_run": len(self.report["tasks"]), "limitations": LIMITATIONS}


def load_history(root: Path, start: str, end: str, duration: str, sources: list[str] | None = None):
    """Load tick trades + Polymarket data for approximate backtests."""
    from ..polymarket.market_discovery import Market
    root = Path(root)
    days = days_between(start, end)
    sources = sources or ["binance", "coinbase"]
    frames = []
    for src in sources:
        for d in days:
            f = root / "ticks" / src / f"{d}.parquet"
            if f.exists():
                frames.append(pd.read_parquet(f, columns=["exch_ts", "price", "qty", "side", "source"]))
    trades = pd.concat(frames).sort_values("exch_ts", kind="stable") if frames else pd.DataFrame()
    mk = [pd.read_parquet(root / "polymarket" / "markets" / duration / f"{d}.parquet") for d in days
          if (root / "polymarket" / "markets" / duration / f"{d}.parquet").exists()]
    pr = [pd.read_parquet(root / "polymarket" / "prices" / duration / f"{d}.parquet") for d in days
          if (root / "polymarket" / "prices" / duration / f"{d}.parquet").exists()]
    markets = []
    if mk:
        for r in pd.concat(mk).to_dict("records"):
            r["extra"] = json.loads(r["extra"]) if isinstance(r.get("extra"), str) else {}
            r = {k: (None if isinstance(v, float) and pd.isna(v) else v) for k, v in r.items()}
            markets.append(Market.from_dict(r))
    prices = pd.concat(pr).sort_values("t") if pr else pd.DataFrame(columns=["slug", "token", "outcome", "t", "p"])
    return trades, prices, markets
