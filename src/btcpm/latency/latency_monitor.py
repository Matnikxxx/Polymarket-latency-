"""Move-event latency monitor.

A *move* opens when one venue's own mid return over `lookback_s` crosses
`threshold_bps` (no move open in that direction). For the next `horizon_s` it records,
for each other venue, the first time its own return crosses `confirm_bps` in the same
direction (both local-receipt lag and exchange-timestamp lag), the first Chainlink
update (and first same-direction update), and Polymarket reactions per market:
first mid move >= 1 tick in the move direction, 80% repricing toward the model fair
value at detection, and how long the executable edge stayed open.

Receipt-time lags measure what this machine could act on (delivery + discovery).
Exchange-time lags approximate price discovery but include cross-venue clock offsets.
They are reported separately and never mixed.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import asdict, dataclass, field

from ..feeds.feed_normalizer import ExchangeState
from ..feeds.timestamp_manager import ClockMonitor
from .latency_statistics import by_group, summarize


@dataclass
class MoveRecord:
    id: int
    direction: int
    t0: float
    t0_exch: float | None
    leader: str
    leader_ret_bps: float
    hour_utc: int
    vol_regime: str
    reactions: dict = field(default_factory=dict)        # source -> {recv_lag, exch_lag}
    chainlink: dict = field(default_factory=dict)
    polymarket: dict = field(default_factory=dict)       # slug -> {...}
    cl_value0: float | None = None
    features: dict = field(default_factory=dict)          # momentum features at detection
    composite0: float | None = None
    post_ret_bps: float | None = None                     # composite return t0 -> t0+horizon, signed by direction
    closed: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class LatencyMonitor:
    def __init__(self, lookback_s: float = 2.0, threshold_bps: float = 5.0, confirm_bps: float = 2.5,
                 horizon_s: float = 15.0, cooldown_s: float = 3.0, max_records: int = 5000) -> None:
        self.lookback_s, self.threshold_bps, self.confirm_bps = lookback_s, threshold_bps, confirm_bps
        self.horizon_s, self.cooldown_s = horizon_s, cooldown_s
        self.clock = ClockMonitor()
        self.open: list[MoveRecord] = []
        self.done: list[MoveRecord] = []
        self.max_records = max_records
        self._ids = itertools.count(1)
        self._last_open = {1: -1e18, -1: -1e18}
        self.new_moves: list[MoveRecord] = []      # drained by the engine to attach baselines

    # ---- exchange -----------------------------------------------------
    def on_exchange(self, source: str, st: ExchangeState, recv_ts: float, exch_ts: float | None,
                    vol_regime: str = "na") -> None:
        self.clock.observe(source, exch_ts, recv_ts)
        r = st.ret_bps(recv_ts, self.lookback_s)
        if r is None:
            return
        for mv in self.open:
            if source != mv.leader and source not in mv.reactions and r * mv.direction >= self.confirm_bps:
                mv.reactions[source] = {
                    "recv_lag": recv_ts - mv.t0,
                    "exch_lag": (exch_ts - mv.t0_exch) if (exch_ts and mv.t0_exch) else None,
                }
        if abs(r) >= self.threshold_bps:
            d = 1 if r > 0 else -1
            if recv_ts - self._last_open[d] >= self.cooldown_s and not any(m.direction == d for m in self.open):
                mv = MoveRecord(next(self._ids), d, recv_ts, exch_ts, source, r,
                                time.gmtime(recv_ts).tm_hour, vol_regime)
                self.open.append(mv)
                self.new_moves.append(mv)
                self._last_open[d] = recv_ts

    # ---- chainlink ----------------------------------------------------
    def on_chainlink(self, value: float, ref_ts: float, recv_ts: float, prev_value: float | None) -> None:
        for mv in self.open:
            if mv.cl_value0 is None:
                mv.cl_value0 = prev_value
            c = mv.chainlink
            if "first_update_recv_lag" not in c:
                c["first_update_recv_lag"] = recv_ts - mv.t0
                c["first_update_ref_lag"] = ref_ts - mv.t0
            if "same_dir_recv_lag" not in c and mv.cl_value0 and (value - mv.cl_value0) * mv.direction > 0:
                c["same_dir_recv_lag"] = recv_ts - mv.t0
                c["same_dir_ref_lag"] = ref_ts - mv.t0
                c["change_bps"] = 1e4 * (value / mv.cl_value0 - 1)

    # ---- polymarket ---------------------------------------------------
    def attach_market(self, mv: MoveRecord, slug: str, duration: str, mid0: float | None, fair_up0: float | None,
                      ask_side0: float | None, fee_side0: float, tick: float, tau: float | None = None) -> None:
        fair_side = None if fair_up0 is None else (fair_up0 if mv.direction > 0 else 1 - fair_up0)
        edge0 = None if (fair_side is None or ask_side0 is None) else fair_side - ask_side0 - fee_side0
        mv.polymarket[slug] = {"duration": duration, "mid0": mid0, "fair_up0": fair_up0, "ask_side0": ask_side0,
                               "edge0": edge0, "tick": tick, "fair_side0": fair_side, "fee0": fee_side0, "tau": tau}

    def on_book(self, slug: str, up_mid: float | None, ask_side_fn, recv_ts: float) -> None:
        """ask_side_fn(direction) -> current best ask of the token that benefits from that direction."""
        for mv in self.open:
            pm = mv.polymarket.get(slug)
            if not pm or pm["mid0"] is None or up_mid is None:
                continue
            ch = (up_mid - pm["mid0"]) * mv.direction
            if "first_reaction_lag" not in pm and ch >= pm["tick"] * 0.5:
                pm["first_reaction_lag"] = recv_ts - mv.t0
            if pm["fair_up0"] is not None and "reprice80_lag" not in pm:
                target = abs(pm["fair_up0"] - pm["mid0"])
                if target >= pm["tick"] and ch >= 0.8 * target:
                    pm["reprice80_lag"] = recv_ts - mv.t0
            if pm["edge0"] is not None and pm["edge0"] > 0 and "opportunity_window" not in pm:
                a = ask_side_fn(mv.direction)
                if a is not None and a >= pm["fair_side0"] - pm["fee0"]:
                    pm["opportunity_window"] = recv_ts - mv.t0

    # ---- lifecycle ----------------------------------------------------
    def tick(self, now: float, composite_now: float | None = None) -> list[MoveRecord]:
        closed = [m for m in self.open if now - m.t0 >= self.horizon_s]
        if closed:
            self.open = [m for m in self.open if now - m.t0 < self.horizon_s]
            for m in closed:
                m.closed = True
                if m.composite0 and composite_now:
                    m.post_ret_bps = 1e4 * (composite_now / m.composite0 - 1) * m.direction
                for pm in m.polymarket.values():
                    if pm.get("edge0") is not None and pm["edge0"] > 0:
                        pm.setdefault("opportunity_window", None)   # None = still open at horizon
            self.done.extend(closed)
            del self.done[:-self.max_records]
        return closed

    # ---- reports ------------------------------------------------------
    def report(self) -> dict:
        recs = [m.to_dict() for m in self.done]
        sources = sorted({s for r in recs for s in r["reactions"]} | {r["leader"] for r in recs})
        leaders = {s: sum(1 for r in recs if r["leader"] == s) for s in sources}
        ex_recv = {s: summarize([r["reactions"][s]["recv_lag"] for r in recs if s in r["reactions"]]) for s in sources}
        ex_exch = {s: summarize([r["reactions"][s]["exch_lag"] for r in recs if s in r["reactions"]]) for s in sources}
        pm = [(r, slug, d) for r in recs for slug, d in r["polymarket"].items()]
        return {
            "moves": len(recs),
            "leader_counts": leaders,
            "exchange_reaction_recv": ex_recv,
            "exchange_reaction_exch": ex_exch,
            "delivery_latency": self.clock.summary(),
            "chainlink_first_update": summarize([r["chainlink"].get("first_update_recv_lag") for r in recs]),
            "chainlink_same_dir": summarize([r["chainlink"].get("same_dir_recv_lag") for r in recs]),
            "polymarket_first_reaction": summarize([d.get("first_reaction_lag") for _, _, d in pm]),
            "polymarket_reprice80": summarize([d.get("reprice80_lag") for _, _, d in pm]),
            "opportunity_window": summarize([d.get("opportunity_window") for _, _, d in pm]),
            "opportunities_with_edge": sum(1 for _, _, d in pm if (d.get("edge0") or 0) > 0),
            "pm_reaction_by_duration": by_group([d for _, _, d in pm], lambda d: d["duration"], lambda d: d.get("first_reaction_lag")),
            "pm_reaction_by_hour": by_group([dict(d, hour=r["hour_utc"]) for r, _, d in pm], lambda d: f"{d['hour']:02d}", lambda d: d.get("first_reaction_lag")),
            "pm_reaction_by_vol": by_group([dict(d, v=r["vol_regime"]) for r, _, d in pm], lambda d: d["v"], lambda d: d.get("first_reaction_lag")),
            "recent": recs[-50:],
        }
