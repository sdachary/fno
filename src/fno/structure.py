"""Daily-bar structure zones for the visual chart (order-block idea donor:
heysanjeevv/market-lab, MIT — see third_party/NOTICE.md).

This is a *visual* read of published OHLC bars, not a trading rule and not a
decision input. It uses candle geometry only: a swing high/low over a fixed
lookback, and the last opposite-colour candle before a break of that swing.
No numeric threshold is invented and no order path exists.
"""

from __future__ import annotations

from math import isfinite
from typing import Any

LOOKBACK = 3          # pivot window in sessions; presentation, not a threshold
WINDOW = 40           # bars shown on the chart
ZONE_LIFE = 12        # sessions a zone stays visible


def analyse(bars: list[dict[str, Any]]) -> dict[str, Any]:
    """Return recent OHLC bars, swing levels and unbroken structure zones."""
    usable = []
    for bar in bars:
        try:
            o, h, l, c = (float(bar[k]) for k in ("open", "high", "low", "close"))
        except (KeyError, TypeError, ValueError):
            continue
        if all(isfinite(v) for v in (o, h, l, c)):
            usable.append({"date": str(bar.get("date", "")), "open": o,
                           "high": h, "low": l, "close": c})
    if len(usable) < 2 * LOOKBACK + 2:
        return {"state": "unavailable", "reason": "insufficient_bars",
                "candles": [], "levels": [], "zones": []}

    swings: list[dict[str, Any]] = []
    for i in range(LOOKBACK, len(usable) - LOOKBACK):
        window = usable[i - LOOKBACK:i + LOOKBACK + 1]
        if usable[i]["high"] == max(b["high"] for b in window):
            swings.append({"index": i, "kind": "high", "price": usable[i]["high"]})
        if usable[i]["low"] == min(b["low"] for b in window):
            swings.append({"index": i, "kind": "low", "price": usable[i]["low"]})

    zones: list[dict[str, Any]] = []
    for swing in swings:
        i = swing["index"]
        for j in range(i + 1, min(i + ZONE_LIFE, len(usable))):
            bar = usable[j]
            broke = (bar["close"] > swing["price"] if swing["kind"] == "high"
                     else bar["close"] < swing["price"])
            if not broke:
                continue
            # The last opposite-colour candle before the break is the zone.
            candidates = [b for b in usable[max(0, i - 5):i + 1]
                          if (b["close"] < b["open"] if swing["kind"] == "high"
                              else b["close"] > b["open"])]
            if not candidates:
                break
            zone_bar = candidates[-1]
            zones.append({
                "kind": "bullish" if swing["kind"] == "high" else "bearish",
                "low": zone_bar["low"], "high": zone_bar["high"],
                "formed": i, "broken_at": j,
            })
            break

    # Drop zones that price has since closed through.
    last = usable[-1]["close"]
    live = [z for z in zones
            if not ((z["kind"] == "bullish" and last < z["low"])
                    or (z["kind"] == "bearish" and last > z["high"]))]
    return {
        "state": "ok",
        "candles": usable[-WINDOW:],
        "levels": [{"kind": s["kind"], "price": s["price"]} for s in swings[-6:]],
        "zones": live[-4:],
    }
