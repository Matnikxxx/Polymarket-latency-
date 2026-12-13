"""Exchange connector registry."""
from . import binance, bybit, coinbase, kraken, okx

FEEDS = {
    "binance": binance.BinanceFeed,
    "coinbase": coinbase.CoinbaseFeed,
    "okx": okx.OkxFeed,
    "bybit": bybit.BybitFeed,
    "kraken": kraken.KrakenFeed,
}
MODULES = {"binance": binance, "coinbase": coinbase, "okx": okx, "bybit": bybit, "kraken": kraken}


def build_feeds(settings, on_event) -> list:
    fh = settings.feed_health
    out = []
    for name, cfg in settings.exchanges.items():
        if not cfg.enabled:
            continue
        out.append(FEEDS[name](cfg.ws_urls, on_event, symbol=cfg.symbol, stale_after_s=fh.stale_after_s,
                               reconnect_base_s=fh.reconnect_base_s, reconnect_max_s=fh.reconnect_max_s,
                               app_ping_interval_s=fh.app_ping_interval_s, dedup_cache=fh.dedup_cache))
    return out
