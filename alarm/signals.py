"""Builds signals.json for the MT5 EA: BUY / SELL / CLOSE / WAIT per symbol.

Rules (daily candles from Yahoo Finance, the same source the bot already uses):
  BUY   price > 50-day avg > 200-day avg  and RSI(14) between 45 and 70
  SELL  price < 50-day avg < 200-day avg  and RSI(14) between 30 and 55
  Otherwise neutral. If a symbol was BUY/SELL and turns neutral, one CLOSE is sent.

A signal keeps the same id until its direction changes, so the EA opens ONE trade
per change of direction (it will not re-enter after a stop-out until the trend flips).
Stop loss / take profit are left out on purpose: the EA sets them from live ATR.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from . import scoring, sources

# Yahoo symbol -> broker symbol (put any broker suffix such as "m" in the EA input instead)
SYMBOLS = {
    "EURUSD=X": "EURUSD",
    "GBPUSD=X": "GBPUSD",
    "USDJPY=X": "USDJPY",
    "AUDUSD=X": "AUDUSD",
    "USDCAD=X": "USDCAD",
    "USDCHF=X": "USDCHF",
    "NZDUSD=X": "NZDUSD",
    "BTC-USD": "BTCUSD",
}
VALID_HOURS = 6   # the EA ignores a signal after this long without a refresh


def direction(closes):
    """Return (BUY|SELL|NEUTRAL, reason)."""
    closes = [c for c in closes if c]
    if len(closes) < 200:
        return "NEUTRAL", "not enough history"
    p = closes[-1]
    s50, s200 = scoring.sma(closes, 50), scoring.sma(closes, 200)
    r = scoring.rsi(closes)
    if r is None:
        return "NEUTRAL", "no RSI"
    if p > s50 > s200 and 45 <= r <= 70:
        return "BUY", f"uptrend, RSI {r:.0f}"
    if p < s50 < s200 and 30 <= r <= 55:
        return "SELL", f"downtrend, RSI {r:.0f}"
    return "NEUTRAL", f"no clear trend, RSI {r:.0f}"


def build(state, now):
    """Update state['signals'] and return the dict to publish as signals.json."""
    mem = state.setdefault("signals", {})
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {y: pool.submit(sources.yahoo, y) for y in SYMBOLS}

    out = []
    for yahoo_sym, broker_sym in SYMBOLS.items():
        try:
            q = futures[yahoo_sym].result()
            want, why = direction(q["closes"])
        except Exception as exc:  # noqa: BLE001 - one bad symbol must not break the rest
            print(f"[signal skipped] {yahoo_sym}: {exc}")
            continue

        prev = mem.get(broker_sym, {})
        prev_action, sig_id = prev.get("action"), prev.get("id")

        if want in ("BUY", "SELL"):
            action = want
            if prev_action != want:
                sig_id = f"{broker_sym}-{want}-{now:%Y%m%d%H%M}"
        elif prev_action in ("BUY", "SELL"):
            action = "CLOSE"
            sig_id = f"{broker_sym}-CLOSE-{now:%Y%m%d%H%M}"
        elif prev_action == "CLOSE":
            action = "CLOSE"
        else:
            out.append({"id": f"{broker_sym}-WAIT", "symbol": broker_sym,
                        "action": "WAIT", "reason": why})
            continue

        mem[broker_sym] = {"action": action, "id": sig_id}
        out.append({"id": sig_id, "symbol": broker_sym, "action": action, "reason": why,
                    "expires": (now + timedelta(hours=VALID_HOURS)).isoformat()})

    return {"updated": now.isoformat(), "signals": out}
