"""Promotion gates for candidate strategies (gap G5).

A combinatorial search over N candidates produces a winner by chance. A
candidate is promoted only if it (1) beats a random-entry control on the same
window, (2) clears the policy expectancy floor, and (3) survives a Bonferroni
correction for the number of candidates tried. Any missing measurement is a
blocking reason, never a silent pass.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

RESEARCH_PATH = Path("config/research.toml")


class Unconfigured(ValueError):
    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__("unconfigured: " + key)


def load_research(path: str | Path = RESEARCH_PATH) -> dict[str, Any]:
    with open(path, "rb") as f:
        return tomllib.load(f)


def require(config: dict[str, Any], key: str) -> Any:
    section, _, name = key.partition(".")
    value = config.get(section, {}).get(name) if isinstance(config.get(section), dict) else None
    if value is None or value == "" or (isinstance(value, float) and value != value):
        raise Unconfigured(key)
    return value


def evaluate_promotion(
    *,
    expectancy: float | None,
    random_expectancy: float | None,
    p_value: float | None,
    n_candidates: int,
    min_expectancy_inr: float,
    alpha: float,
    correction_floor: int = 2,
) -> tuple[bool, list[str]]:
    """Return (promoted, reasons). Reasons are codes, not prose thresholds."""
    reasons: list[str] = []
    for name, value in (("expectancy", expectancy),
                        ("random_expectancy", random_expectancy),
                        ("p_value", p_value)):
        if value is None:
            reasons.append("unconfigured: " + name)
    if reasons:
        return False, reasons
    if expectancy <= min_expectancy_inr:
        reasons.append("below_policy_expectancy_floor")
    if expectancy <= random_expectancy:
        reasons.append("does_not_beat_random_entry")
    if not 0 <= p_value <= 1:
        reasons.append("invalid_p_value")
    else:
        corrected = alpha / max(correction_floor, n_candidates)
        if p_value >= corrected:
            reasons.append("fails_multiplicity_correction")
    return not reasons, reasons
