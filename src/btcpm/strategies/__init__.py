from .latency_momentum import LatencyMomentumStrategy
from .pure_latency import PureLatencyStrategy

REGISTRY = {"pure_latency": PureLatencyStrategy, "latency_momentum": LatencyMomentumStrategy}


def build_strategies(settings, only: list[str] | None = None) -> dict:
    return {n: REGISTRY[n](cfg) for n, cfg in settings.strategies.items()
            if cfg.enabled and n in REGISTRY and (only is None or n in only)}
