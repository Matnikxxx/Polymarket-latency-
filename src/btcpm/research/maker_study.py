"""Paper test of posting prices for Polymarket liquidity rewards. Read-only: no order is ever sent.

collect() records order books once a minute and, at the end, every public trade in the same markets.
simulate() then replays pretend quotes against those real trades:
  * market choice, quote distance (half the reward band) and size (the market's minimum) were fixed before any result;
  * a quote rests for one minute; a trade fills it only after the visible size ahead of it, or when it traded through it;
  * rewards follow docs.polymarket.com/programs/liquidity-rewards, assuming the strongest competition the book allows.
Two versions run on the same data: "switch" re-picks the markets every hour, selling leftover shares in those it leaves
(primary since the second session); "stay" keeps the first picks.
Cases: best marks leftover shares at mid; realistic sells them into the book and pays the fee; worst also halves rewards and
makes each fill 1 cent worse. Our quotes cannot move other traders here, which a real order could.
"""
from __future__ import annotations

import asyncio
import math
import time

import httpx

from ..exchanges.base import RestError, get_json

CLOB, DATA = ["https://clob.polymarket.com"], ["https://data-api.polymarket.com"]
MARKETS, MAX_MIN_SIZE, MIN_RATE, STEP_S, FEE = 20, 50, 20.0, 60, 0.05     # 0.05: highest category fee
DIST = 0.5                                                                # quote distance as a share of the reward band


def rate(m: dict) -> float:
    return sum(float(c.get("rate_per_day") or 0) for c in m.get("rewards_config") or [])


def adjusted_mid(book: dict, min_size: float) -> float | None:
    b = [p for p, s in book["bids"] if s >= min_size]
    a = [p for p, s in book["asks"] if s >= min_size]
    return (max(b) + min(a)) / 2 if b and a else None


def side_scores(book: dict, mid: float, v: float) -> tuple[float, float]:
    q = lambda xs: sum(((v - abs(p - mid)) / v) ** 2 * s for p, s in xs if abs(p - mid) < v)
    return q(book["bids"]), q(book["asks"])


def q_min(one: float, two: float, mid: float) -> float:
    return max(min(one, two), max(one, two) / 3) if 0.10 <= mid <= 0.90 else min(one, two)


def rivals(book: dict, mid: float, v: float) -> float:
    """Largest total score other makers can have: every order paired two-sided, leftovers scored one-sided."""
    one, two = side_scores(book, mid, v)
    return min(one, two) + (abs(one - two) / 3 if 0.10 <= mid <= 0.90 else 0.0)


def quotes(book: dict, m: dict, dist: float, inv: float) -> tuple[float | None, float | None, float] | None:
    """(bid, ask, mid) for one minute; at 2x size of inventory only the side that reduces it."""
    mid, v, tick = adjusted_mid(book, m["min_size"]), m["spread"], book["tick"]
    if mid is None:
        return None
    bid = round(math.floor((mid - dist * v) / tick + 1e-9) * tick, 6)
    ask = round(math.ceil((mid + dist * v) / tick - 1e-9) * tick, 6)
    cap = 2 * m["min_size"]
    return (bid if inv < cap and bid >= tick else None), (ask if inv > -cap and ask <= 1 - tick else None), mid


def yes_view(t: dict, yes_token: str) -> tuple[str, float]:
    """Buying No at p is the same trade as selling Yes at 1 - p."""
    if t["token"] == yes_token:
        return t["side"], t["price"]
    return ("SELL" if t["side"] == "BUY" else "BUY"), 1 - t["price"]


def fill(trades: list[tuple[str, float, float]], side: str, price: float, size: float, ahead: float) -> float:
    """Shares of our quote taken by takers of `side` (SELL hits a bid) during one minute."""
    got = 0.0
    for s, p, z in trades:
        if s != side:
            continue
        through = p <= price - 1e-9 if side == "SELL" else p >= price + 1e-9
        got += z if through else max(0.0, z - ahead)
        ahead = max(0.0, ahead - z)
    return min(size, got)


def simulate(m: dict, books: list[dict], trades: list[dict], end: float, dist: float = DIST) -> dict:
    """books: [{t, bids, asks, tick, rate}] in time order for the Yes token."""
    size, inv, cash, reward, fills, peak, quoted = m["min_size"], 0.0, 0.0, 0.0, 0.0, 0.0, 0
    tr = sorted((t["t"], *yes_view(t, m["token"]), t["size"]) for t in trades)
    for i, b in enumerate(books):
        stop = books[i + 1]["t"] if i + 1 < len(books) else end
        q = quotes(b, m, dist, inv)
        if q is None:
            continue
        bid, ask, mid = q
        now = [(s, p, z) for t, s, p, z in tr if b["t"] < t <= stop]
        got_b = fill(now, "SELL", bid, size, sum(s for p, s in b["bids"] if p >= bid)) if bid else 0.0
        got_a = fill(now, "BUY", ask, size, sum(s for p, s in b["asks"] if p <= ask)) if ask else 0.0
        peak = max(peak, max(inv, 0) + max(-inv, 0) + size * ((bid or 0) + (1 - ask if ask else 0)))
        if got_b or got_a:
            inv += got_b - got_a
            cash += got_a * (ask or 0) - got_b * (bid or 0)
            fills += got_b + got_a
        else:                                              # a filled minute earns nothing: the quote was gone
            v = m["spread"]
            s = lambda p: ((v - abs(p - mid)) / v) ** 2 * size if p and abs(p - mid) < v else 0.0
            ours = q_min(s(bid), s(ask), mid)
            if ours:
                quoted += 1
                reward += b["rate"] / 1440 * min(stop - b["t"], STEP_S * 2) / 60 * ours / (ours + rivals(b, mid, v))
    last = books[-1]
    gone = end - last["t"] > 600 or not last["bids"] or not last["asks"]     # book vanished: assume it settled against us
    side = [] if gone else sorted(last["bids"], reverse=True) if inv > 0 else sorted(last["asks"])
    left, sold = abs(inv), cash
    for p, z in side + [(0.0 if inv > 0 else 1.0, math.inf)]:
        n = min(left, z)
        sold += math.copysign(n * p, inv) - n * FEE * p * (1 - p)
        left -= n
    mark = (0.0 if inv > 0 else 1.0) if gone else (max(p for p, _ in last["bids"]) + min(p for p, _ in last["asks"])) / 2
    return {"question": m["question"], "event": m["event"], "rate": books[0]["rate"], "size": size, "minutes": len(books), "quoted": quoted,
            "fills": fills, "inventory": inv, "book_gone": gone, "capital": peak, "reward": reward, "trading": sold,
            "best": reward + cash + inv * mark, "realistic": reward + sold, "worst": reward / 2 + sold - 0.01 * fills}


async def _book(client: httpx.AsyncClient, token: str) -> dict | None:
    try:
        d = await get_json(client, CLOB, "/book", {"token_id": token}, retries=2)
        lv = lambda xs: [(float(x["price"]), float(x["size"])) for x in xs or []]
        return {"t": time.time(), "bids": lv(d.get("bids")), "asks": lv(d.get("asks")), "tick": float(d.get("tick_size") or 0.01)}
    except RestError:
        return None


async def reward_markets(client: httpx.AsyncClient) -> list[dict]:
    out, q = [], {"page_size": 500, "order_by": "rate_per_day", "position": "DESC"}
    while True:
        d = await get_json(client, CLOB, "/rewards/markets/multi", q)
        out += [m for m in d["data"] if rate(m) >= MIN_RATE]
        if not d["data"] or rate(d["data"][-1]) < MIN_RATE or d.get("next_cursor") in (None, "", "LTE="):
            return out
        q["next_cursor"] = d["next_cursor"]


async def choose(client: httpx.AsyncClient, sem: asyncio.Semaphore, rewards: list[dict]) -> list[dict]:
    """Highest expected reward for a minimum-size quote; one market per event."""
    soon = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 2 * 86400))
    pool = [{"cond": m["condition_id"], "question": m["question"], "event": str(m["event_id"]), "token": m["tokens"][0]["token_id"],
             "min_size": float(m["rewards_min_size"]), "spread": float(m["rewards_max_spread"]) / 100, "rate": rate(m)}
            for m in rewards
            if 0 < m["rewards_min_size"] <= MAX_MIN_SIZE and m["rewards_max_spread"] > 0 and str(m.get("end_date") or "") >= soon
            and 0.10 <= float(m["tokens"][0]["price"]) <= 0.90]

    async def score(m: dict) -> None:
        async with sem:
            b = await _book(client, m["token"])
        q = b and quotes(b, m, DIST, 0.0)
        m["expect"] = 0.0
        if q and q[0] and q[1] and 0.10 <= q[2] <= 0.90:
            one, two = side_scores({"bids": [(q[0], m["min_size"])], "asks": [(q[1], m["min_size"])]}, q[2], m["spread"])
            ours = q_min(one, two, q[2])
            m["expect"] = m["rate"] * ours / (ours + rivals(b, q[2], m["spread"])) if ours else 0.0
    await asyncio.gather(*(score(m) for m in pool))
    print(f"{len(pool)} reward markets fit the size and price limits", flush=True)
    picked: dict[str, dict] = {}
    for m in sorted(pool, key=lambda m: -m["expect"]):
        if m["expect"] > 0 and len(picked) < MARKETS:
            picked.setdefault(m["event"], m)
    return list(picked.values())


async def collect(minutes: int) -> dict:
    sem = asyncio.Semaphore(8)
    async with httpx.AsyncClient() as client:
        ms: dict[str, dict] = {}                           # every market ever picked; all are recorded to the end
        books: dict[str, list] = {}
        picks: list[dict] = []

        async def pick() -> None:
            try:
                rewards = await reward_markets(client)
                chosen = await choose(client, asyncio.Semaphore(4), rewards)
            except RestError as e:
                print("re-pick failed, keeping the old markets:", e, flush=True)
                return
            now = {m["condition_id"]: rate(m) for m in rewards}
            for m in chosen:
                ms.setdefault(m["cond"], m)
                books.setdefault(m["cond"], [])
            for m in ms.values():                          # pools can change, e.g. at midnight UTC
                m["rate"] = now.get(m["cond"], 0.0)
            picks.append({"t": time.time(), "conds": [m["cond"] for m in chosen]})

        async def snap(m: dict) -> None:
            async with sem:
                b = await _book(client, m["token"])
            if b:                                          # keep only what scoring, the queue and the exit need
                near = lambda xs, best: [x for x in xs if abs(x[0] - best) <= 0.15]
                b["bids"] = near(b["bids"], max((p for p, _ in b["bids"]), default=0))
                b["asks"] = near(b["asks"], min((p for p, _ in b["asks"]), default=1))
                books[m["cond"]].append({**b, "rate": m["rate"]})
        await pick()
        if not picks:
            raise RestError("could not pick any market")
        start, repick = picks[0]["t"], None
        for i in range(minutes):
            await asyncio.sleep(max(0.0, start + i * STEP_S - time.time()))
            if i and i % 60 == 0:
                repick = asyncio.create_task(pick())       # in the background: the minute snapshots go on
            await asyncio.gather(*(snap(m) for m in list(ms.values())))
        if repick:
            await repick
        end = time.time()
        await asyncio.sleep(60)                            # let the trade feed catch up
        trades: dict[str, list] = {}

        async def load(m: dict) -> None:
            q, rows = {"condition": m["cond"], "limit": 1000}, []
            while True:
                async with sem:
                    d = await get_json(client, DATA, "/v2/trades", q, retries=6)
                rows += [{"t": x["timestamp"], "token": x["token_id"], "side": x["side"], "price": x["price"], "size": x["size"]}
                         for x in d["data"] if start <= x["timestamp"] <= end]
                cur = d["pagination"].get("next_cursor")
                if not cur or not d["data"] or d["data"][-1]["timestamp"] < start:
                    break
                q["cursor"] = cur
            trades[m["cond"]] = rows
        await asyncio.gather(*(load(m) for m in ms.values()))
    return {"start": start, "end": end, "markets": list(ms.values()), "picks": picks, "books": books, "trades": trades}


def spells(picks: list[dict], end: float) -> list[tuple[str, float, float]]:
    """(market, from, to) for each unbroken stretch in which a market stayed picked."""
    out, live = [], {}
    for p in picks:
        for c in [c for c in live if c not in p["conds"]]:
            out.append((c, live.pop(c), p["t"]))
        for c in p["conds"]:
            live.setdefault(c, p["t"])
    return out + [(c, t, end) for c, t in live.items()]


def grade(rec: dict) -> dict:
    ms, end = {m["cond"]: m for m in rec["markets"]}, rec["end"]
    picks = rec.get("picks") or [{"t": rec["start"], "conds": list(ms)}]
    out = {"start": rec["start"], "hours": (end - rec["start"]) / 3600}
    for name, ps in (("switch", picks), ("stay", picks[:1])):
        rows = []
        for c, t0, t1 in spells(ps, end):
            books = [b for b in rec["books"][c] if t0 <= b["t"] < t1]
            if books:
                rows.append({"from": t0, "to": t1, **simulate(ms[c], books, [t for t in rec["trades"][c] if t0 <= t["t"] <= t1], t1)})
        out[name] = {k: sum(r[k] for r in rows) for k in ("best", "realistic", "worst", "reward", "trading", "fills")}
        out[name]["capital"] = max((sum(r["capital"] for r in rows if r["from"] <= p["t"] < r["to"]) for p in ps), default=0.0)
        out[name]["markets"] = rows
    return out
