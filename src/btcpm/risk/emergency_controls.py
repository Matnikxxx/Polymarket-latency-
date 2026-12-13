"""Kill switch / emergency paper shutdown.

Triggers (any): manual flag (control file / dashboard / STOP workflow), daily-loss limit,
drawdown limit, prolonged feed outage. Once tripped, new entries are blocked; with
`flatten=True` the engine exits all paper positions at executable bids.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass
class KillSwitch:
    tripped: bool = False
    reason: str = ""
    since: float | None = None
    flatten: bool = False

    def trip(self, reason: str, now: float, flatten: bool = False) -> None:
        if not self.tripped:
            self.tripped, self.reason, self.since = True, reason, now
        self.flatten = self.flatten or flatten

    def reset(self) -> None:
        self.tripped, self.reason, self.since, self.flatten = False, "", None, False

    def to_dict(self) -> dict:
        return asdict(self)
