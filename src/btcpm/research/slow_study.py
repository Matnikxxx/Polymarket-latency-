"""Slow markets: buy once, hold to the result (public history, no orders).

Universe: Yes/No markets listed at least 7 days before their scheduled end, sports games excluded.
Decisions happen only on Mondays 12:00 UTC, so the time of the result never picks the entry time.
Rules were fixed before any result was seen: longshot_no (primary), favourite (secondary).
The first run kept only markets with a final volume of at least 50,000 USD. Upsets attract volume, so that filter favours
surprises; the second run samples a quarter of all events from 1,000 USD and adds fade_yes, chosen from the first run.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import numpy as np

from ..exchanges.base import RestError, get_json

GAMMA, DATA = ["https://gamma-api.polymarket.com"], ["https://data-api.polymarket.com"]
MIN_VOLUME, SAMPLE, HORIZON_D, STALE_S, STAKE = 1_000, 4, 60, 2 * 86400, 10.0
CATEGORIES = ("geopolitics", "sports", "crypto", "politics", "economy", "finance", "tech", "weather", "mentions",
              "pop-culture", "culture")


def _ts(s: str) -> float:
    d = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def parse_market(m: dict) -> dict | None:
    tags = [t.get("slug") for t in m.get("tags") or []]
    try:
        if json.loads(m["outcomes"]) != ["Yes", "No"] or "games" in tags:
            return None
        payout = [float(x) for x in json.loads(m["outcomePrices"])]
        closed = bool(m["closed"]) and bool(m.get("closedTime"))
        fee = 0.0 if m.get("feesEnabled") is False and "geopolitics" in tags else float((m.get("feeSchedule") or {}).get("rate", 0.05))
        return {"id": m["id"], "q": m["question"], "event": str((m.get("events") or [{"id": m["id"]}])[0]["id"]),
                "cat": next((c for c in CATEGORIES if c in tags), "other"), "token": json.loads(m["clobTokenIds"])[0],
                "start": _ts(m["startDate"]), "end": _ts(m["endDate"]), "volume": float(m.get("volumeNum") or 0), "fee": fee,
                "closed": _ts(m["closedTime"]) if closed else None,
                "yes": payout[0] if closed and abs(sum(payout) - 1) < 1e-6 else None}
    except (KeyError, ValueError, TypeError, IndexError):
        return None


def mondays(start: float, end: float) -> list[float]:
    d = datetime.fromtimestamp(start, timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    d += timedelta(days=-d.weekday() % 7)
    out = []
    while d.timestamp() < end:
        if d.timestamp() >= start:
            out.append(d.timestamp())
        d += timedelta(days=7)
    return out


def snapshots(m: dict, hist: list[dict]) -> list[dict]:
    """Price known at each Monday, and the next one seen after it (what an order would have met)."""
    pts = [p for p in hist if p["resolution_seconds"] > 0]     # drops the settlement point
    out = []
    for t in mondays(max(m["start"] + 86400, m["end"] - HORIZON_D * 86400), min(m["end"], m["closed"] or m["end"])):
        known = [p for p in pts if t - STALE_S <= p["timestamp"] + p["resolution_seconds"] <= t]
        if known:
            later = [p for p in pts if t <= p["timestamp"] <= t + 86400]
            out.append({"t": t, "p": known[-1]["price"], "p_next": (later or known[-1:])[0]["price"]})
    return out


async def collect(month: str) -> dict:
    """All qualifying markets whose scheduled end is in `month` (YYYY-MM)."""
    first = datetime.fromisoformat(month + "-01").replace(tzinfo=timezone.utc)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
    sem, found, failed = asyncio.Semaphore(6), {}, 0
    async with httpx.AsyncClient() as client:
        async def day(d: datetime, closed: str) -> None:
            q = {"limit": 100, "closed": closed, "include_tag": "true", "volume_num_min": MIN_VOLUME, "end_date_min": iso(d),
                 "end_date_max": iso(d + timedelta(days=1)), "start_date_max": iso(d - timedelta(days=6))}
            while True:
                async with sem:
                    r = await get_json(client, GAMMA, "/markets/keyset", q)
                for raw in r["markets"]:
                    m = parse_market(raw)
                    if m and int(m["event"]) % SAMPLE == 0 and m["end"] - m["start"] >= 7 * 86400:
                        found[m["id"]] = m
                if not r.get("next_cursor"):
                    return
                q["after_cursor"] = r["next_cursor"]

        async def history(m: dict) -> None:
            nonlocal failed
            q = {"token_id": m["token"], "interval": "max", "bucket_seconds": 10800}
            hist: list[dict] = []
            try:
                while True:
                    async with sem:
                        r = await get_json(client, DATA, "/v2/prices-history", q, retries=6)
                    hist += r["data"] or []
                    cur = (r.get("pagination") or {}).get("next_cursor")
                    if not cur:
                        break
                    q["cursor"] = cur
                m["snaps"] = snapshots(m, hist)
            except RestError:
                failed += 1

        days = [first + timedelta(days=i) for i in range(31) if (first + timedelta(days=i)).month == first.month]
        await asyncio.gather(*(day(d, c) for d in days for c in ("true", "false")))
        await asyncio.gather(*(history(m) for m in found.values()))
    return {"month": month, "failed": failed, "markets": [m for m in found.values() if m.get("snaps")]}


def longshot_no(p_yes: float) -> str | None:
    return "No" if 0.05 <= p_yes <= 0.20 else None


def favourite(p_yes: float) -> str | None:
    return "Yes" if 0.80 <= p_yes <= 0.95 else "No" if 0.05 <= p_yes <= 0.20 else None


def fade_yes(p_yes: float) -> str | None:
    return "No" if 0.80 <= p_yes <= 0.95 else None


def bets(markets: list[dict], rule) -> list[dict]:
    """First qualifying Monday per market, 10 USD each. Best: price seen. Realistic/worst: next price +1/+2 cents."""
    out = []
    for m in markets:
        s, side = next(((s, rule(s["p"])) for s in m["snaps"] if rule(s["p"])), (None, None))
        if s is None or m["yes"] is None:
            continue
        px = lambda p: p if side == "Yes" else 1 - p
        win = px(m["yes"])

        def pnl(price: float) -> float:
            price = min(price, 0.999)
            return STAKE / price * (win - price - m["fee"] * price * (1 - price))
        out.append({"event": m["event"], "cat": m["cat"], "t": s["t"], "price": px(s["p"]), "win": win, "side": side,
                    "days": (m["closed"] - s["t"]) / 86400, "best": pnl(px(s["p"])), "realistic": pnl(px(s["p_next"]) + 0.01),
                    "worst": pnl(px(s["p_next"]) + 0.02)})
    return out


def summarize(b: list[dict]) -> dict:
    """Totals, with a bootstrap over events because markets of one event settle together."""
    if not b:
        return {"bets": 0}
    out = {"bets": len(b), "price": float(np.mean([x["price"] for x in b])), "win": float(np.mean([x["win"] for x in b])),
           "days": float(np.mean([x["days"] for x in b]))}
    ev: dict[str, list] = {}
    for x in b:
        ev.setdefault(x["event"], []).append(x)
    out["events"] = len(ev)
    rng = np.random.default_rng(1)
    for k in ("best", "realistic", "worst"):
        g = np.array([sum(x[k] for x in v) for v in ev.values()])
        out[k] = float(g.sum())
        out[k + "_ci"] = [float(q) for q in np.quantile([g[rng.integers(0, len(g), len(g))].sum() for _ in range(2000)], (.025, .975))]
    return out
