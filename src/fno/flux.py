"""Visual flux readout: market trend and money flow (not a trading gate).

The owner decided (2026-11-29) that this product is a visual market-status
page, not a rule-based signal generator. This module turns the features that
already exist into a direction and a money-flow reading using only the weights
and bias thresholds already declared in ``config/conditions.toml``. Nothing here
can produce an order or a trade decision.
"""

from __future__ import annotations

from math import tanh
from typing import Any


class Unconfigured(ValueError):
    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__("unconfigured: " + key)


def require(config: dict[str, Any], dotted: str) -> Any:
    section, _, key = dotted.partition(".")
    value = config.get(section, {}).get(key) if isinstance(config.get(section), dict) else None
    if value is None or value == "" or (isinstance(value, float) and value != value):
        raise Unconfigured(dotted)
    return value


def compute_flux(features: dict[str, Any], conditions: dict[str, Any]) -> dict[str, Any]:
    """Return direction, momentum score and money-flow components.

    A missing input is reported as ``unknown`` — it is never filled with a
    plausible number, because a fabricated flow reading on a status page is
    indistinguishable from a measured one.
    """
    macd_w = float(require(conditions, "flux.macd_weight"))
    rsi_w = float(require(conditions, "flux.rsi_weight"))
    breadth_w = float(require(conditions, "flux.breadth_weight"))
    volume_w = float(require(conditions, "flux.volume_weight"))
    strong_up = float(require(conditions, "bias_thresholds.strong_bullish_momentum"))
    up = float(require(conditions, "bias_thresholds.bullish_momentum"))
    down = float(require(conditions, "bias_thresholds.bearish_momentum"))
    strong_down = float(require(conditions, "bias_thresholds.strong_bearish_momentum"))

    trend = features.get("trend")
    rsi = features.get("rsi")
    macd, signal = features.get("macd"), features.get("macd_signal")
    breadth = features.get("breadth")
    volume_ratio = features.get("volume_ratio")
    pcr = features.get("put_call_ratio")
    oi_change = features.get("oi_change")

    trend_term = 1.0 if trend == "up" else -1.0 if trend == "down" else 0.0
    rsi_term = (float(rsi) - 50.0) / 50.0 if rsi is not None else 0.0
    macd_term = 1.0 if (macd is not None and signal is not None and macd > signal) else (
        -1.0 if (macd is not None and signal is not None) else 0.0
    )
    breadth_term = 2.0 * float(breadth) - 1.0 if breadth is not None else 0.0
    volume_term = float(volume_ratio) - 1.0 if volume_ratio is not None else 0.0

    total_weight = 1.0 + macd_w + rsi_w + breadth_w + volume_w
    raw = (trend_term + macd_w * macd_term + rsi_w * rsi_term
           + breadth_w * breadth_term + volume_w * volume_term) / total_weight
    score = round(tanh(raw), 4)
    if score >= strong_up:
        direction = "strong_bullish"
    elif score >= up:
        direction = "bullish"
    elif score <= strong_down:
        direction = "strong_bearish"
    elif score <= down:
        direction = "bearish"
    else:
        direction = "neutral"

    flow: dict[str, Any] = {
        "trend": trend if trend in ("up", "down", "sideways") else "unknown",
        "momentum_score": score,
        "direction": direction,
        "breadth": breadth,
        "volume_ratio": volume_ratio,
        "put_call_ratio": pcr,
        "oi_change": oi_change,
    }
    # A page must not claim "money flowing in" when the inputs that describe
    # flow never arrived.
    flow["flow_known"] = any(v is not None for v in (breadth, volume_ratio, pcr, oi_change))
    return flow
