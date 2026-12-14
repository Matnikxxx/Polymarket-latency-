# API documentation and integration decisions

All endpoints are **public, read-only market data.** No authenticated endpoint, no
order endpoint and no signing code exist in this repository (a test enforces this).

## How formats were verified

The build container could not reach exchange or Polymarket documentation hosts
(blocked by its network proxy). Message formats were therefore taken from:

- the exchanges' official API documentation (URLs below and in each connector's
  docstring), as known at build time;
- Polymarket's **official** client libraries from PyPI/npm, read as source:
  `py-clob-client` (REST paths `/book`, `/fee-rate`, `/prices-history`, `/time`) and
  `@polymarket/real-time-data-client` (RTDS host, `"ping"` keepalive, subscribe format);
- Polymarket help-centre and docs pages found by web search (market rules, fees).

Parsers are written defensively (unknown fields ignored, alternative field names
accepted, parse errors counted not fatal). **Live verification happens in GitHub
Actions runs** — see [VERIFICATION_STATUS.md](VERIFICATION_STATUS.md) for what was
actually confirmed against live servers.

## Exchanges

| Venue | WebSocket | Channels | Timestamps | Sequence / dedup |
|---|---|---|---|---|
| Binance spot | `wss://stream.binance.com:9443/stream?streams=btcusdt@trade/btcusdt@bookTicker` (fallback `wss://data-stream.binance.vision`) | trade, bookTicker | trade `T`, event `E`; bookTicker has none | trade id `t` consecutive; bookTicker `u` |
| Coinbase Advanced Trade | `wss://advanced-trade-ws.coinbase.com` | `level2` (arrives as `l2_data`), `market_trades`, `heartbeats` — one subscribe message per channel, no auth | `event_time`, trade `time` (ISO, ns) | `sequence_num` per connection; trade id |
| OKX v5 public | `wss://ws.okx.com:443/ws/v5/public` (8443 fallback; server notice says 8443 is being retired) | `trades`, `bbo-tbt` | `ts` ms | `seqId`; trade id; text `ping` keepalive |
| Bybit v5 spot | `wss://stream.bybit.com/v5/public/spot` | `publicTrade.BTCUSDT`, `orderbook.1.BTCUSDT` | `T`, `ts` ms | orderbook `u`; trade id `i`; `{"op":"ping"}` |
| Kraken v2 | `wss://ws.kraken.com/v2` | `trade`, `ticker` with `event_trigger: "bbo"` | `timestamp` ISO | trade id; `{"method":"ping"}` |

REST (server time, candles): Binance `/api/v3/time`, `/api/v3/klines` (fallback
`data-api.binance.vision`); Coinbase Exchange `/time`, `/products/BTC-USD/candles`;
OKX `/api/v5/public/time`, `/api/v5/market/history-candles`; Bybit `/v5/market/time`,
`/v5/market/kline`; Kraken `/0/public/Time`, `/0/public/OHLC`. Bulk Binance history:
`https://data.binance.vision/data/spot/daily/aggTrades/BTCUSDT/...zip`.

Docs: developers.binance.com/docs/binance-spot-api-docs, docs.cdp.coinbase.com/advanced-trade,
okx.com/docs-v5, bybit-exchange.github.io/docs/v5, docs.kraken.com/api.

### Geoblocking

Binance (`stream.binance.com`, `api.binance.com`) returns HTTP 451 to US IPs; Bybit
may return 403. GitHub-hosted runners are often in the US. Decisions: Binance falls
back to its market-data-only hosts (`data-stream.binance.vision`,
`data-api.binance.vision`); any venue still blocked is reported as failed, marked
unhealthy, and the session continues on the rest (`risk.min_healthy_exchanges`, default 3).

## Polymarket

| Use | Endpoint |
|---|---|
| Market discovery | Gamma `GET https://gamma-api.polymarket.com/events?slug=<slug>` (fallback `/markets?slug=`) |
| Order book snapshot | CLOB `GET https://clob.polymarket.com/book?token_id=` |
| Fee rate | CLOB `GET /fee-rate?token_id=` (`base_fee`) |
| Price history (approximate backtests) | CLOB `GET /prices-history?market=<token>&startTs&endTs&fidelity=1` |
| Live book updates | `wss://ws-subscriptions-clob.polymarket.com/ws/market`, subscribe `{"assets_ids":[...],"type":"market"}`, keepalive text `PING` |
| Chainlink BTC/USD (settlement source) | **Not available without credentials** (see "Platform changes"). Legacy RTDS client kept, disabled by default (`chainlink.rtds_enabled`). |

Market-channel events handled: `book`, `price_change` (current `price_changes[]` and
legacy `changes[]`), `last_trade_price`, `tick_size_change`.

### Market discovery (no hardcoded ids)

Slugs are derived from the clock: `btc-updown-5m-<unix start>`,
`btc-updown-15m-<unix start>`, `bitcoin-up-or-down-<month>-<day>-<h><am|pm>-et`
(hourly, New York time). The current and next windows are queried every 20 s. Token
ids, threshold ("price to beat"), rules and status come from the Gamma response.

### Resolution rules (parsed per market)

From market descriptions at build time: 5 m and 15 m markets resolve Up if the
Chainlink BTC/USD data-stream price at the end is ≥ the price at the start (ties Up).
Hourly markets resolve on the Binance BTCUSDT 1 h candle (close ≥ open). Some sources
mention time-averaging; if a description names an averaging window it is parsed and
used (`chainlink.default_twap_seconds` otherwise, default 0). The parsed rule is stored
with each market and shown on the dashboard.

### Fees

Taker fee = `shares × rate × (p(1−p))^exponent`, makers pay none. Rates in
`config/settings.yaml` (`0.05` for 5 m/15 m crypto markets per the docs fee table at
build time; `0.07` for hourly as a conservative placeholder). The live session reads
`/fee-rate` per token and logs it next to the configured rate so differences are
visible. Fee schedules change: re-check `docs.polymarket.com/trading/fees`.

### Platform changes (verified live, 2026-12-13)

The legacy RTDS socket `wss://ws-live-data.polymarket.com` now answers every price
subscription with:

    {"body":{"message":"Price topics moved to PolyBolt (wss://ws-live-v2.polymarket.com/ws), ..."},"statusCode":400}

PolyBolt protocol, read from Polymarket's official `@polymarket/client` (0.23.0) and
`@polymarket/bindings` (0.21.0) npm packages: URL `wss://ws-live-v2.polymarket.com/ws`;
channels `price.crypto`, `price.crypto.twap` (60 s window), `price.equity`,
`price.equity.twap`; a connection must first send
`{"op":"auth","auth":{"apiKey","secret","passphrase"}}` with **Polymarket CLOB API
credentials**, optionally plus `chainlink_api_key` (error code `chainlink_key_required`
exists). Price subscriptions are exposed only on the SDK's *secure* (authenticated) client.

CLOB API credentials belong to a Polymarket trading account and are derived by signing
with the account's wallet key. Optional, by the owner's decision: if the GitHub Secret
`POLYBOLT_WALLET_KEY` holds the key of a dedicated **unfunded** wallet, the live session
derives credentials (EIP-712 `ClobAuth` attestation, `GET /auth/derive-api-key`, falling
back to `POST /auth/api-key`) and opens a read-only PolyBolt price socket
(`src/btcpm/chainlink/polybolt.py`). No order code exists; a test enforces that the
`ClobAuth` attestation is the only signature in the source.

Gamma price fields (20 min live session, `connectivity.gamma_price_fields`): open markets
expose `event.eventMetadata.priceToBeat`, first seen 86–250 s after window start (polled
every 20 s). Resolved markets add `event.eventMetadata.finalPrice`, about 90–150 s after the
window ends. `finalPrice` of each 5 m window equals the next window's `priceToBeat` exactly
(5 of 5 checked), so it is the same Chainlink boundary value, not an extra anchor.

The engine uses it to fill a missing `priceToBeat` early (`Engine._fill_open`, labelled
`price_to_beat_source: previous_final_price`). Live (25 min): 4 fills. The 15 m window
1797250500 got its open 98 s after start, against 364 s for Gamma's own field (266 s
earlier). Two 5 m fills came 372–400 s after start, after those windows had ended, because
`finalPrice` itself was late. Gamma's `priceToBeat` for 5 m windows was seen 231–284 s
after start, so most of a 5 m window still runs without an official open.

Until an official open exists, the predictor estimates it as composite-at-open × exp(basis)
(`threshold_type: reconstructed`, 3 bps of threshold uncertainty added to the predictive
spread); the official value replaces it when published. Live (25 min): `no_prediction`
rejections fell from +382 to +110 (`pure_latency`) and to +92 (`latency_momentum`) per
session. The remainder is mostly windows that opened before the session started (open not
observed). Hourly markets resolve on Binance and are never given a Chainlink open.

Live result (12 min session): credentials derived, `authed`, `subscribed`. The request
pinned `provider: chainlink`, but the server confirmed `provider: pyth` (the SDK says a pin
"may fall back or be ignored") and sent an empty `btc/usd` snapshot and no updates. So
**Chainlink is not available through PolyBolt without a Chainlink key**. Only payloads
with `source == "chainlink"` would count as official; Pyth is never substituted.

Consequence and replacement: the official Chainlink stream is not observed live. The
Chainlink-vs-exchange basis is instead anchored on each 5 m/15 m market's official
`priceToBeat` (a Chainlink value at window start, from Gamma) against the exchange
composite observed at that moment (`chainlink.anchor_basis_from_price_to_beat`). The
settlement reference is then `composite × e^basis`, labelled **reconstructed**. Trading
on it is allowed while the latest anchor is younger than `chainlink.max_anchor_age_s`.
Chainlink-lag latency statistics are empty in this mode (no stream to time).

## Chainlink

- Settlement reference: Chainlink Data Streams BTC/USD. Previously relayed by RTDS
  (labelled `official`); now behind PolyBolt credentials, so reconstructed from
  price-to-beat anchors (see above).
- Optional cross-check (`chainlink.onchain_check: true`): the on-chain BTC/USD price-feed
  aggregator on Ethereum via a public RPC (`BTCPM_ETH_RPC_URL`). This is a different
  product (heartbeat/deviation updates) and is labelled `onchain_feed`, never used as
  the settlement value.
- No public history of Data Streams values exists; history comes from recordings.
