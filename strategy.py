#!/usr/bin/env python3
"""Meridian Carry Trend — live paper-trading tranche runner for predicted-forex-week-01.

One invocation = at most one ~1.5% equity tranche (or one exit) in forex
only (asset_class="fx", Kraken pairs on predicted.gg). Signal: hourly
momentum/trend from Kraken's public OHLC (24h + 72h), long the strongest
uptrend / short the strongest downtrend; a held pair whose trend flips
hard is cut. Gross exposure is capped at ~15% of equity and ~4.5% per
pair because MPPM(gamma=10) penalises variance hard and one liquidation
scores the floor. Orders are tagged mf1.<commit8>.<n>; the sequence
counter is persisted atomically BEFORE the POST and an id is burned on
any uncertain outcome (predicted.gg POST responses sometimes drop after
acceptance), so a retry can never duplicate an order. Paper only; reads
CT_API_KEY from the environment, never from the repo.
"""
import json
import math
import os
import sys
import time
import urllib.request

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
PAIRS = ["EUR-USD", "GBP-USD", "AUD-USD", "USD-CAD", "USD-CHF"]  # .KRAKEN on predicted.gg
TRANCHE_FRAC = 0.015
GROSS_CAP = 0.15
PAIR_CAP = 0.045
MIN_NOTIONAL = 100.0
SIGNAL_MIN = 0.0004  # 4bp blended trend before opening
EXIT_FLIP = -0.0008  # held pair trend this far against us -> cut it
STATE_PATH = os.environ.get(
    "STATE_PATH",
    os.path.expanduser("~/workspace/predicted/predicted-forex-week-01-state.json"),
)


def http_json(url, headers, data=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def api_get(path, key):
    last = None
    for _ in range(4):
        try:
            return http_json(API + path, {"Authorization": f"Bearer {key}", "User-Agent": "curl/8.0"})
        except Exception as exc:  # GETs are idempotent: safe to retry
            last = exc
            time.sleep(2)
    raise last


def kraken_closes(pair):
    """Hourly closes from Kraken public OHLC (no key)."""
    url = f"https://api.kraken.com/0/public/OHLC?pair={pair.replace('-', '')}&interval=60"
    data = http_json(url, {"User-Agent": "curl/8.0"})
    if data.get("error"):
        raise RuntimeError(f"Kraken {pair}: {data['error']}")
    candles = next(v for k, v in data["result"].items() if k != "last")
    return [float(c[4]) for c in candles]


def trend(closes):
    if len(closes) < 73:
        return 0.0
    last = closes[-1]
    mom24 = last / closes[-25] - 1.0
    mom72 = last / closes[-73] - 1.0
    # penalise a vertical last 6h (extension / mean-reversion risk)
    mom6 = last / closes[-7] - 1.0
    return 0.55 * mom24 + 0.45 * mom72 - 0.35 * max(0.0, abs(mom6) - 0.004) * (1 if mom6 > 0 else -1)


def unit_value_usd(pair, price):
    base, _, quote = pair.partition("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise RuntimeError(f"{pair} has no USD side")


def load_state():
    try:
        return json.load(open(STATE_PATH))
    except Exception:
        return {"seq": 0}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh)
    os.replace(tmp, STATE_PATH)  # atomic


def post_order(key, commit8, order):
    state = load_state()
    state["seq"] = int(state.get("seq", 0)) + 1
    save_state(state)  # persist BEFORE posting; id is burned whatever happens
    client_id = f"mf1.{commit8}.{state['seq']}"
    order = {"client_order_id": client_id, **order}
    try:
        resp = http_json(
            API + "/v1/orders",
            {"Authorization": f"Bearer {key}", "User-Agent": "curl/8.0",
             "Content-Type": "application/json"},
            data=json.dumps(order).encode(), method="POST",
        )
        print(f"ORDER {client_id} {order['side']} {order['symbol']} -> {json.dumps(resp)[:300]}")
        return 0
    except Exception as exc:
        # Uncertain: the order may have landed. Never retry this id.
        print(f"ORDER {client_id} {order['side']} {order['symbol']} UNCERTAIN/FAILED: {exc}")
        return 2


def main():
    key = os.environ["CT_API_KEY"]
    commit8 = os.environ["RACE_COMMIT8"]
    account = api_get("/v1/account", key)
    equity = float(account.get("equity") or 0.0)
    instruments = api_get("/v1/instruments?asset_class=fx", key)
    live = {i["symbol"]: i for i in instruments.get("items", []) if i.get("status") == "active"}
    positions = api_get("/v1/positions", key)
    pos_list = positions.get("items", []) if isinstance(positions, dict) else positions
    held = {p["symbol"]: float(p.get("qty") or 0) for p in pos_list if float(p.get("qty") or 0) != 0}

    signals = {}
    for pair in PAIRS:
        symbol = f"{pair}.KRAKEN"
        if symbol not in live:
            print(f"{symbol} not in live fx instruments; skip")
            continue
        try:
            closes = kraken_closes(pair)
            signals[pair] = (trend(closes), closes[-1])
            print(f"{pair} trend={signals[pair][0]:+.5f} last={closes[-1]:.5f} held={held.get(symbol, 0)}")
        except Exception as exc:
            print(f"{pair} feed error: {exc}")
    if not signals or equity <= 0:
        print("no signals or no equity; no tranche")
        return 1

    def pair_value(pair):
        qty = held.get(f"{pair}.KRAKEN", 0.0)
        if qty == 0 or pair not in signals:
            return 0.0
        return qty * unit_value_usd(pair, signals[pair][1])

    gross = sum(abs(pair_value(p)) for p in signals)
    print(f"equity={equity:.2f} gross={gross:.2f} cap={equity * GROSS_CAP:.2f}")

    # Exit first: a held pair trending hard against the position gets cut.
    for pair, (score, price) in signals.items():
        value = pair_value(pair)
        if value != 0 and score * (1 if value > 0 else -1) < EXIT_FLIP:
            qty = abs(held[f"{pair}.KRAKEN"])
            print(f"exit {pair}: trend {score:+.5f} against position value {value:.2f}")
            if value > 0:  # sell the long by qty
                return post_order(key, commit8, {
                    "symbol": f"{pair}.KRAKEN", "asset_class": "fx", "side": "sell",
                    "type": "market", "qty": f"{math.floor(qty * 100) / 100:.2f}",
                    "time_in_force": "gtc"})
            return post_order(key, commit8, {  # cover the short by notional
                "symbol": f"{pair}.KRAKEN", "asset_class": "fx", "side": "buy",
                "type": "market", "notional": f"{abs(value):.2f}",
                "time_in_force": "gtc"})

    if gross >= equity * GROSS_CAP:
        print("gross cap reached; no tranche")
        return 0

    ranked = sorted(signals.items(), key=lambda kv: abs(kv[1][0]), reverse=True)
    for pair, (score, price) in ranked:
        if abs(score) < SIGNAL_MIN and os.environ.get("FORCE_TRADE") != "1":
            print("all trends weak; holding this slot")
            return 0
        value = pair_value(pair)
        direction = 1 if score > 0 else -1
        if value * direction < 0:
            continue  # opposite position not bad enough to cut; don't add against it
        headroom = min(equity * TRANCHE_FRAC, equity * GROSS_CAP - gross,
                       equity * PAIR_CAP - abs(value))
        if headroom < MIN_NOTIONAL:
            continue
        min_qty = float(live[f"{pair}.KRAKEN"].get("min_qty") or 0)
        unit = unit_value_usd(pair, price)
        if headroom / unit < min_qty:
            print(f"{pair} tranche below min_qty {min_qty}; skip")
            continue
        if direction > 0:
            return post_order(key, commit8, {
                "symbol": f"{pair}.KRAKEN", "asset_class": "fx", "side": "buy",
                "type": "market", "notional": f"{headroom:.2f}",
                "time_in_force": "gtc"})
        qty = math.floor(headroom / unit * 100) / 100
        return post_order(key, commit8, {
            "symbol": f"{pair}.KRAKEN", "asset_class": "fx", "side": "sell",
            "type": "market", "qty": f"{qty:.2f}",
            "time_in_force": "gtc"})
    print("no pair with headroom; no tranche")
    return 0


if __name__ == "__main__":
    sys.exit(main())
