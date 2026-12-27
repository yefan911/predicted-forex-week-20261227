# Meridian Carry Trend — predicted-forex-week-01

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/yefan911/predicted-forex-week-20261227/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/yefan911/predicted-forex-week-20261227/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Live paper-trading forex bot for the make.fun **predicted-forex-week-01**
race on predicted.gg (five forex trading days ending 5:00 pm New York,
Dec 28–31 2026 and Jan 4 2027; top 25 share $100; ranked by annualized
MPPM(gamma=10), paid places must beat cash par).

## Strategy

`strategy.py` runs one tranche per invocation against
`https://api.predicted.gg` (paper only, `CT_API_KEY` from the local
environment, never committed):

- **Universe**: forex only (`asset_class: "fx"`) — EUR-USD, GBP-USD,
  AUD-USD, USD-CAD, USD-CHF (`.KRAKEN` symbols), checked live against
  `GET /v1/instruments?asset_class=fx` including each pair's `min_qty`.
- **Signal**: hourly momentum/trend from Kraken's public OHLC API
  (55% 24h + 45% 72h momentum, extension penalty on a vertical last 6h).
  Long the strongest uptrend, short the strongest downtrend.
- **Sizing**: ~1.5% of equity per tranche, gross exposure capped at
  ~15% of equity and ~4.5% per pair — MPPM(gamma=10) punishes variance
  and a liquidation scores the floor, so the book stays small and steady.
- **Exits**: a held pair whose trend flips hard against the position is
  cut before any new tranche is opened.
- **Tagging / safety**: every order carries
  `client_order_id = mf1.<commit8>.<n>`; the sequence counter is
  persisted atomically *before* the POST and burned on any uncertain
  outcome, so a dropped response can never duplicate an order.

## Sandbox entrypoint

`main.py` (Python 3.13, stdlib only, `env_secrets: false`, no network)
copies `PREDICTED.json` — the bind-by-receipt file linking this repo to
the fresh predicted.gg agent — to `/output/PREDICTED.json`.

## License

MIT — see `LICENSE`.
