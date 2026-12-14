"""Automatic discovery of Polymarket BTC Up/Down markets (5m, 15m, hourly).

Slugs are deterministic and derived from the window start, so no market id is hardcoded:
  5m : btc-updown-5m-<unix start>      (start aligned to 300 s)
  15m: btc-updown-15m-<unix start>     (start aligned to 900 s)
  1h : bitcoin-up-or-down-<month>-<day>-<h><am|pm>-et   (window start in America/New_York)
Metadata comes from the Gamma API (GET /events?slug=..., fallback GET /markets?slug=...).
Resolution source / averaging rules are parsed from each market's own description text,
never assumed globally.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from ..exchanges.base import get_json
from ..feeds.timestamp_manager import parse_iso

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
DURATION_S = {"5m": 300, "15m": 900, "1h": 3600}


@dataclass
class Market:
    slug: str
    duration: str
    start_ts: float
    end_ts: float
    up_token: str = ""
    down_token: str = ""
    condition_id: str = ""
    market_id: str = ""
    question: str = ""
    description: str = ""
    resolution_source: str = "unknown"     # chainlink | binance | unknown
    twap_seconds: float = 0.0
    price_to_beat: float | None = None
    price_to_beat_type: str = "missing"    # official | reconstructed | missing
    active: bool = False
    closed: bool = False
    accepting_orders: bool = False
    volume: float = 0.0
    liquidity: float = 0.0
    best_bid: float | None = None
    best_ask: float | None = None
    tick_size: float = 0.01
    min_order_size: float = 5.0
    outcome: str | None = None             # "Up" | "Down" once officially resolved
    final_price: float | None = None       # official Chainlink close (Gamma eventMetadata.finalPrice)
    found: bool = False
    extra: dict = field(default_factory=dict)

    def tau(self, now: float) -> float:
        return self.end_ts - now

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Market":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def window_start(now: float, duration: str) -> float:
    if duration == "1h":
        dt = datetime.fromtimestamp(now, ET).replace(minute=0, second=0, microsecond=0)
        return dt.timestamp()
    n = DURATION_S[duration]
    return float(int(now // n) * n)


def slug_for(duration: str, start: float) -> str:
    if duration in ("5m", "15m"):
        return f"btc-updown-{duration}-{int(start)}"
    dt = datetime.fromtimestamp(start, ET)
    h = dt.hour % 12 or 12
    ampm = "am" if dt.hour < 12 else "pm"
    return f"bitcoin-up-or-down-{dt.strftime('%B').lower()}-{dt.day}-{h}{ampm}-et"


def candidate_windows(now: float, duration: str, lookahead: int = 1) -> list[tuple[str, float, float]]:
    out, s = [], window_start(now, duration)
    for _ in range(lookahead + 1):
        e = s + DURATION_S[duration]
        out.append((slug_for(duration, s), s, e))
        s = e
    return out


_TWAP_RE = re.compile(r"(\d+)\s*[- ]?\s*(?:second|sec|s)\b[^.]{0,60}?(?:twap|time[- ]weighted|average)", re.I)
_TWAP_RE2 = re.compile(r"(?:twap|time[- ]weighted average)[^.]{0,60}?(\d+)\s*[- ]?\s*(?:second|sec)", re.I)


def parse_rules(description: str, resolution_source: str = "") -> tuple[str, float]:
    text = f"{description} {resolution_source}".lower()
    src = "chainlink" if "chainlink" in text else ("binance" if "binance" in text else "unknown")
    m = _TWAP_RE.search(text) or _TWAP_RE2.search(text)
    return src, float(m.group(1)) if m else 0.0


def _loads(v, default):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return default
    return v if v is not None else default


def _find_key(obj, key: str, depth: int = 0):
    if depth > 4:
        return None
    if isinstance(obj, dict):
        if key in obj and obj[key] not in (None, ""):
            return obj[key]
        for v in obj.values():
            r = _find_key(v, key, depth + 1)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_key(v, key, depth + 1)
            if r is not None:
                return r
    return None


def price_fields(obj, path: str = "", depth: int = 0, out: dict | None = None) -> dict:
    """Every scalar field whose name mentions price (diagnostic: which reference values Gamma exposes)."""
    out = {} if out is None else out
    if depth > 4:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            q = f"{path}.{k}" if path else k
            if isinstance(v, (dict, list)):
                if k != "markets" or depth == 0:
                    price_fields(v, q, depth + 1, out)
            elif "price" in k.lower() and k not in ("outcomePrices",):
                out[q] = v
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:3]):
            price_fields(v, f"{path}[{i}]", depth + 1, out)
    return out


def parse_gamma_market(mk: dict, event: dict | None, duration: str, start: float, end: float, slug: str,
                       default_twap: float = 0.0) -> Market:
    outcomes = [str(o).lower() for o in _loads(mk.get("outcomes"), [])]
    tokens = _loads(mk.get("clobTokenIds"), [])
    up = down = ""
    if len(tokens) == 2 and len(outcomes) == 2:
        iu = outcomes.index("up") if "up" in outcomes else 0
        up, down = tokens[iu], tokens[1 - iu]
    desc = mk.get("description") or (event or {}).get("description") or ""
    src, twap = parse_rules(desc, mk.get("resolutionSource") or (event or {}).get("resolutionSource") or "")
    if mk.get("endDate"):
        try:
            end = parse_iso(mk["endDate"])
        except ValueError:
            pass
    ptb = _find_key(event or {}, "priceToBeat") or _find_key(mk, "priceToBeat")
    m = Market(
        slug=slug, duration=duration, start_ts=start, end_ts=end, up_token=str(up), down_token=str(down),
        condition_id=mk.get("conditionId", ""), market_id=str(mk.get("id", "")), question=mk.get("question", ""),
        description=desc, resolution_source=src, twap_seconds=twap or default_twap,
        active=bool(mk.get("active")), closed=bool(mk.get("closed")), accepting_orders=bool(mk.get("acceptingOrders")),
        volume=float(mk.get("volume") or 0), liquidity=float(mk.get("liquidity") or 0),
        best_bid=float(mk["bestBid"]) if mk.get("bestBid") not in (None, "") else None,
        best_ask=float(mk["bestAsk"]) if mk.get("bestAsk") not in (None, "") else None,
        tick_size=float(mk.get("orderPriceMinTickSize") or 0.01), min_order_size=float(mk.get("orderMinSize") or 5),
        found=bool(up and down),
    )
    if ptb is not None:
        try:
            m.price_to_beat, m.price_to_beat_type = float(ptb), "official"
        except (TypeError, ValueError):
            pass
    fp = _find_key(event or {}, "finalPrice") or _find_key(mk, "finalPrice")
    try:
        m.final_price = float(fp) if fp is not None else None
    except (TypeError, ValueError):
        pass
    prices = [float(p) for p in _loads(mk.get("outcomePrices"), [])]
    if m.closed and len(prices) == 2 and sorted(prices) == [0.0, 1.0] and outcomes:
        m.outcome = outcomes[prices.index(1.0)].capitalize()
    m.extra = {"uma_status": mk.get("umaResolutionStatus"), "outcome_prices": prices,
               "price_fields": price_fields({"event": event or {}, "market": mk})}
    return m


class MarketDiscovery:
    def __init__(self, gamma_url: str, durations: list[str], lookahead: int = 1,
                 default_twap: dict[str, float] | None = None) -> None:
        self.gamma = [gamma_url]
        self.durations = durations
        self.lookahead = lookahead
        self.default_twap = default_twap or {}

    async def fetch(self, client: httpx.AsyncClient, duration: str, slug: str, start: float, end: float) -> Market:
        ev = None
        try:
            evs = await get_json(client, self.gamma, "/events", {"slug": slug}, retries=2)
            ev = evs[0] if evs else None
        except Exception as e:
            log.debug("gamma events %s: %s", slug, e)
        mk = (ev or {}).get("markets", [None])[0] if ev else None
        if mk is None:
            mks = await get_json(client, self.gamma, "/markets", {"slug": slug}, retries=2)
            mk = mks[0] if mks else None
        if mk is None:
            return Market(slug=slug, duration=duration, start_ts=start, end_ts=end)
        return parse_gamma_market(mk, ev, duration, start, end, slug, self.default_twap.get(duration, 0.0))

    async def discover(self, client: httpx.AsyncClient, now: float) -> list[Market]:
        out = []
        for d in self.durations:
            for slug, s, e in candidate_windows(now, d, self.lookahead):
                try:
                    m = await self.fetch(client, d, slug, s, e)
                except Exception as ex:
                    log.warning("discovery %s failed: %s", slug, ex)
                    continue
                if m.found:
                    out.append(m)
        return out

    def historical_windows(self, duration: str, start: float, end: float) -> list[tuple[str, float, float]]:
        out, s = [], window_start(start, duration)
        while s < end:
            e = s + DURATION_S[duration]
            out.append((slug_for(duration, s), s, e))
            s = e
        return out
