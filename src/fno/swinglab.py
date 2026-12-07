"""Swing Lab structure: pre-declared strategies evaluated in R-multiples.

Idea donor: heysanjeevv/market-lab (MIT, see third_party/NOTICE.md). Rewritten
in fno style: stdlib only, one daily bar per session, no broker, no real order
path, no invented thresholds. A strategy is declared by the caller with its own
rule and stop; missing thresholds mean that strategy is simply not run.

This is a research readout, not the paper book. The single production decision
path remains fno.backtest.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Any, Callable

from fno import features

RESEARCH_PATH = Path("config/research.toml")

DEFAULT_EXIT_R = (1.0, 1.5, 2.0, 3.0)


@dataclass(frozen=True)
class SwingSpec:
    name: str
    rule: Callable[[dict[str, Any]], tuple[bool, float | None]]
    thresholds: dict[str, Any]


def make_specs(thresholds: dict[str, Any]) -> list[SwingSpec]:
    """Declare strategies only for thresholds the caller actually supplied."""
    specs: list[SwingSpec] = []
    if thresholds.get("trend") is not None:
        wanted = thresholds["trend"]
        specs.append(SwingSpec(
            "trend_up", lambda f: (f.get("trend") == wanted, None),
            {"trend": wanted},
        ))
    if thresholds.get("macd_above_signal") is not None:
        wanted = bool(thresholds["macd_above_signal"])
        specs.append(SwingSpec(
            "macd_above_signal",
            lambda f: ((f.get("macd") is not None and f.get("macd_signal") is not None
                        and (f["macd"] > f["macd_signal"]) == wanted), None),
            {"macd_above_signal": wanted},
        ))
    if thresholds.get("rsi_floor") is not None and thresholds.get("rsi_cap") is not None:
        floor, cap = float(thresholds["rsi_floor"]), float(thresholds["rsi_cap"])
        specs.append(SwingSpec(
            "rsi_band",
            lambda f: (f.get("rsi") is not None and floor <= f["rsi"] <= cap, None),
            {"rsi_floor": floor, "rsi_cap": cap},
        ))
    return specs


def load_specs(path: str | Path = RESEARCH_PATH) -> list[SwingSpec]:
    """Declared strategies from config; omitted thresholds are not invented."""
    with open(path, "rb") as f:
        config = tomllib.load(f)
    section = config.get("swing", {})
    if not isinstance(section, dict):
        return []
    return make_specs(section)


def evaluate(
    spec: SwingSpec,
    sessions: list[dict[str, Any]],
    *,
    exit_r: tuple[float, ...] = DEFAULT_EXIT_R,
) -> dict[str, Any]:
    """Evaluate one declared rule on the index; entry at the next session open."""
    outcomes: dict[float, list[float]] = {r: [] for r in exit_r}
    mfe: list[float] = []
    for i, session in enumerate(sessions[:-1]):
        reading = features.compute(session["index"], day=session["date"])
        signal, stop = spec.rule(reading)
        if not signal:
            continue
        next_bars = sessions[i + 1]["index"]
        if not next_bars:
            continue
        entry = float(next_bars[-1]["open"])
        if stop is None:
            # A rule without its own stop uses the session's low, like the
            # donor's structure rules; zero risk is skipped, never guessed.
            stop = min(float(b["low"]) for b in session["index"])
        if not isfinite(entry) or not isfinite(stop) or entry - stop <= 0:
            continue
        risk = entry - stop
        forward = [s["index"][-1] for s in sessions[i + 1:] if s.get("index")]
        if not forward:
            continue
        mfe.append((max(float(b["high"]) for b in forward) - entry) / risk)
        for r in exit_r:
            target = entry + r * risk
            result: float | None = None
            for bar in forward:
                if float(bar["low"]) <= stop:  # stop precedence, as in backtest.py
                    result = -1.0
                    break
                if float(bar["high"]) >= target:
                    result = r
                    break
            outcomes[r].append(result if result is not None else
                               (float(forward[-1]["close"]) - entry) / risk)
    report: dict[str, Any] = {"strategy": spec.name, "signals": len(mfe), "by_exit": {}}
    for r, values in outcomes.items():
        report["by_exit"][str(r)] = {
            "trades": len(values),
            "expectancy_r": sum(values) / len(values) if values else None,
            "hit_rate_pct": (100.0 * sum(1 for v in values if v > 0) / len(values)) if values else None,
        }
    report["mfe_r"] = sum(mfe) / len(mfe) if mfe else None
    return report
