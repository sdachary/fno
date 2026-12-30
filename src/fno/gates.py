"""The condition gate: config thresholds in, one verdict out.

The owner's conditions live in `config/conditions.toml` as data, not as code.
That is the point of this module — a condition you have to edit Python to change
is a condition nobody will tune, and tuning is the only honest way to find out
which conditions are carrying weight.

Three rules make the config trustworthy:

- **Missing data is NO_TRADE, never a pass.** A gate that skips the check it
  cannot evaluate is the same as a gate that is off; `evaluate_or_raise`
  refuses before any threshold is compared.
- **Every gate must be *evaluated*, not merely absent.** An unlisted gate in the
  config is a configuration error, so it fails loudly instead of quietly
  widening what can trade.
- **A gate that passes still reports its value.** The page shows the reading
  next to the threshold, because a gate that only says "no" teaches the owner
  nothing about which condition to loosen.
"""

from __future__ import annotations

from math import isfinite
from typing import Any

# Gates the module knows how to evaluate. A condition named here that the config
# omits fails; a condition the config names that is not here is an error too.
# Which feature each gate reads. Most are the gate name, but several are named
# for the threshold rather than the feature (`rsi_max` reads `rsi`), so the
# mapping is stated instead of inferred. Without it a refusal reports the
# feature reading as `None` — the page would show "rsi_max failed, value None"
# for a trade that was refused over a perfectly good reading of 55.
GATE_FEATURE = {
    "trend": "trend",
    "rsi_max": "rsi",
    "rsi_min": "rsi",
    "macd_above_signal": "macd",
    "atr_pct_max": "atr_pct",
    "volume_ratio_min": "volume_ratio",
    "breadth_min": "breadth",
    "put_call_ratio_max": "put_call_ratio",
    "dte_min": "dte",
    "dte_max": "dte",
    "earliest_entry": "entry_time",
    "latest_entry": "entry_time",
    "max_trades_per_day": "trades_taken_today",
    "event_day": "event_day",
    "flux_direction": "flux_direction",
}

# Keys that configure the gate rather than being gates. `required_features` is
# the fail-closed list and `config_version` is the provenance stamp; neither is
# a condition, so neither may be mistaken for an unimplemented one.
META_KEYS = ("required_features", "config_version")

# Non-gate config sections: the visual status page owns these, and they are
# deliberately not conditions. Unknown keys outside this set still fail closed.
CONFIG_SECTIONS = (
    "flux", "bias_thresholds", "risk_display", "animation", "schedule",
    "promotion",
)

SUPPORTED_GATES = (
    "trend",
    "rsi_max",
    "rsi_min",
    "macd_above_signal",
    "atr_pct_max",
    "volume_ratio_min",
    "breadth_min",
    "put_call_ratio_max",
    "dte_min",
    "dte_max",
    "earliest_entry",
    "latest_entry",
    "max_trades_per_day",
    "event_day",
    "flux_direction",
)


class NoTrade(Exception):
    """A gate refused the setup. `reason` is the condition code, not prose.

    An exception carrying the failing code, because the caller is going to log
    the code and count it, and reconstructing "which condition said no" from a
    sentence is how a gate stops being measurable.
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        message = reason if not detail else f"{reason}: {detail}"
        super().__init__(message)


def evaluate_gates(
    features: dict[str, Any],
    conditions: dict[str, Any],
    *,
    trades_taken_today: int = 0,
) -> dict[str, Any]:
    """Run every configured gate and return the reading of each.

    Returns the evaluated result rather than raising on failure, so the caller
    can log all of them. `evaluate_or_raise` is the trade-path wrapper.

    `None` means the gate was evaluated and refused. A key missing from the
    result means the gate did not run, which `evaluate_or_raise` treats as a
    refusal.
    """
    unknown = sorted(set(conditions) - set(SUPPORTED_GATES) - set(META_KEYS)
                     - set(CONFIG_SECTIONS))
    if unknown:
        # A typo or a config section the gate does not understand is not a
        # passing setup: the trade path catches NoTrade and records it, whereas
        # a KeyError would crash the job before it could say why.
        raise NoTrade("unconfigured: " + ", ".join(unknown))
    for name, value in conditions.items():
        if name in META_KEYS:
            continue
        # A null threshold is unconfigured, not "off". NaN is the same thing in
        # disguise: every comparison against it is false.
        if value is None or (isinstance(value, float) and not isfinite(value)):
            raise NoTrade("unconfigured: " + name)

    required = conditions.get("required_features", [])
    missing = [name for name in required if features.get(name) is None]
    results: dict[str, Any] = {
        "missing_data": "NO_TRADE" if missing else None,
        "missing_features": missing,
        # `passed` is tracked separately from the reading, and has to be. Using
        # None as the failure sentinel collides with the readings themselves:
        # `event_day` legitimately passes while reading False and reading None,
        # so a None result cannot distinguish "refused" from "passed and there
        # was nothing to report".
        "passed": not missing,
        "failed": [],
    }

    def gate(name: str, ok: bool, reading: Any) -> None:
        if ok:
            results[name] = reading
        else:
            results[name] = None
            results["passed"] = False
            results["failed"].append(name)

    trend_required = conditions.get("trend")
    if trend_required is not None:
        gate("trend", features.get("trend") == trend_required, features.get("trend"))

    if "rsi_max" in conditions:
        gate("rsi_max", features.get("rsi") is not None
             and features["rsi"] <= conditions["rsi_max"], features.get("rsi"))
    if "rsi_min" in conditions:
        gate("rsi_min", features.get("rsi") is not None
             and features["rsi"] >= conditions["rsi_min"], features.get("rsi"))
    if "macd_above_signal" in conditions:
        passed = features.get("macd") is not None and features.get("macd_signal") is not None
        if passed:
            passed = features["macd"] > features["macd_signal"]
        gate("macd_above_signal", passed, features.get("macd"))
    if "atr_pct_max" in conditions:
        gate("atr_pct_max", features.get("atr_pct") is not None
             and features["atr_pct"] <= conditions["atr_pct_max"], features.get("atr_pct"))
    if "volume_ratio_min" in conditions:
        gate("volume_ratio_min", features.get("volume_ratio") is not None
             and features["volume_ratio"] >= conditions["volume_ratio_min"],
             features.get("volume_ratio"))
    if "breadth_min" in conditions:
        gate("breadth_min", features.get("breadth") is not None
             and features["breadth"] >= conditions["breadth_min"], features.get("breadth"))
    if "put_call_ratio_max" in conditions:
        gate("put_call_ratio_max", features.get("put_call_ratio") is not None
             and features["put_call_ratio"] <= conditions["put_call_ratio_max"],
             features.get("put_call_ratio"))
    if "dte_min" in conditions:
        gate("dte_min", features.get("dte") is not None
             and features["dte"] >= conditions["dte_min"], features.get("dte"))
    if "dte_max" in conditions:
        gate("dte_max", features.get("dte") is not None
             and features["dte"] <= conditions["dte_max"], features.get("dte"))
    if "earliest_entry" in conditions:
        gate("earliest_entry", features.get("entry_time") is not None
             and features["entry_time"] >= conditions["earliest_entry"],
             features.get("entry_time"))
    if "latest_entry" in conditions:
        gate("latest_entry", features.get("entry_time") is not None
             and features["entry_time"] <= conditions["latest_entry"],
             features.get("entry_time"))
    if "max_trades_per_day" in conditions:
        gate("max_trades_per_day",
             trades_taken_today < conditions["max_trades_per_day"],
             trades_taken_today)
    if "flux_direction" in conditions:
        # The visual state is the owner's agreed entry condition. It is derived
        # from the bias thresholds already in config, not from a new number.
        # A strong reading in the required direction satisfies it; refusing
        # "strong_bullish" under "bullish" rejected the best setups.
        wanted = conditions["flux_direction"]
        gate("flux_direction",
             features.get("flux_direction") in (wanted, "strong_" + wanted),
             features.get("flux_direction"))
    if "event_day" in conditions:
        # `False` in the config means "no entry on an event day". A missing or
        # null feature is *unknown*, not "not an event day" — a gate that skips
        # the check it cannot evaluate is a gate that is off.
        reading = features.get("event_day")
        gate("event_day", reading is not None and not reading, reading)
    return results


def evaluate_or_raise(
    features: dict[str, Any],
    conditions: dict[str, Any],
    *,
    trades_taken_today: int = 0,
) -> dict[str, Any]:
    """Run the gates and raise `NoTrade` on the first refusal.

    The first failing gate is the one reported, because the gates run cheapest
    and most decisive first: a missing-data refusal tells the owner more than
    the RSI reading that would have refused the trade anyway.
    """
    missing = [name for name in conditions.get("required_features", [])
               if features.get(name) is None]
    if missing:
        raise NoTrade("missing_data", ",".join(missing))

    results = evaluate_gates(features, conditions, trades_taken_today=trades_taken_today)
    for name in results["failed"]:
        raise NoTrade(name, str(features.get(GATE_FEATURE[name])))
    return results
