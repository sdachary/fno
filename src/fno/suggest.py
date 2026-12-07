"""Index-level paper suggestions from the live cash-market snapshot.

These are research notes, NOT option orders: entry/stop/target are in Nifty
index points, with no premium, no broker and no fill. The stop fraction and
target rupee ambition are the owner's values already in config/trading.toml;
target points are that rupee amount divided by the configured lot fallback.
"""

from __future__ import annotations

from math import isfinite
from typing import Any

from fno import trading


def build_suggestion(
    live: dict[str, Any] | None, config: dict[str, Any]
) -> dict[str, Any]:
    """Return an explicit unconfigured/blocked state when inputs are missing."""
    if not live or live.get("state") != "ok":
        return {"state": "blocked", "reason": "no_live_snapshot"}
    try:
        entry = float(live["nifty"]["last"])
    except (KeyError, TypeError, ValueError):
        return {"state": "blocked", "reason": "no_index_price"}
    if not isfinite(entry) or entry <= 0:
        return {"state": "blocked", "reason": "invalid_index_price"}
    try:
        stop_pct = float(trading.require(config, "execution.stop_pct"))
        target_inr = float(trading.require(config, "execution.target_inr"))
        lot = float(trading.require(config, "execution.lot_fallback_nifty"))
    except (trading.Unconfigured, TypeError, ValueError) as exc:
        return {"state": "blocked", "reason": str(exc)}
    if not (0 < stop_pct < 1) or not isfinite(target_inr) or not isfinite(lot) or lot <= 0:
        return {"state": "blocked", "reason": "invalid_config"}

    stop = entry * (1.0 - stop_pct)
    target = entry + target_inr / lot
    risk = entry - stop
    reward = target - entry
    breadth = live.get("breadth", {}) or {}
    try:
        rose, fell = float(breadth.get("rose", 0)), float(breadth.get("fell", 0))
    except (TypeError, ValueError):
        rose = fell = 0.0
    bias = "bullish" if rose > fell else "bearish" if fell > rose else "neutral"
    return {
        "state": "paper_suggestion",
        "basis": "live NSE cash index; points, not premium; no order path",
        "timestamp": live.get("timestamp"),
        "decision": bias,
        "entry": round(entry, 2),
        "stop": round(stop, 2),
        "target": round(target, 2),
        "risk_points": round(risk, 2),
        "reward_points": round(reward, 2),
        "reward_to_risk": round(reward / risk, 2) if risk > 0 else None,
    }
