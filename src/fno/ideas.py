"""Idea generation: combinatorial indicator search (KAN-139).

The search only assembles *candidate* strategies from indicators that
``features.compute`` already produces. It invents no trading parameters, touches
no decision path and writes only to the append-only strategy registry. Later
stages (sensitivity, experiments, validation) operate on these same records.
"""

from __future__ import annotations

from itertools import combinations
from pathlib import Path

from fno.strategy import (
    CONDITIONS_PATH,
    REGISTRY_PATH,
    Strategy,
    load_strategies,
    register_strategy,
)

# Exactly the keys fno.features.compute emits. An indicator outside this tuple
# is refused rather than silently producing a candidate that can never be
# computed from the archive.
INDICATORS = (
    "trend",
    "rsi",
    "macd",
    "macd_signal",
    "atr_pct",
    "volume_ratio",
    "breadth",
    "put_call_ratio",
    "oi_change",
    "dte",
)


def candidate_names(max_size: int = 2, indicators: tuple[str, ...] = INDICATORS) -> list[tuple[str, ...]]:
    """All indicator sets of size 1..max_size, in deterministic order."""
    pool = tuple(indicators)
    unknown = sorted(set(pool) - set(INDICATORS))
    if unknown:
        raise ValueError("unknown indicator: " + ", ".join(unknown))
    if not isinstance(max_size, int) or isinstance(max_size, bool) or not 1 <= max_size <= len(pool):
        raise ValueError("unconfigured: max_size")
    return [combo for size in range(1, max_size + 1) for combo in combinations(pool, size)]


def generate_candidates(
    max_size: int = 2, indicators: tuple[str, ...] = INDICATORS
) -> list[Strategy]:
    """Build unfitted candidate records; config_version is filled at registration."""
    return [
        Strategy(
            strategy_id="indset-" + "-".join(names),
            indicator_names=names,
            parameters={},
        )
        for names in candidate_names(max_size, indicators)
    ]


def generate_and_register(
    path: str | Path = REGISTRY_PATH,
    conditions_path: str | Path = CONDITIONS_PATH,
    max_size: int = 2,
    indicators: tuple[str, ...] = INDICATORS,
) -> int:
    """Append new candidates; return how many were written. Re-running is a no-op."""
    candidates = generate_candidates(max_size, indicators)
    known = {s.strategy_id for s in load_strategies(path)}
    written = 0
    for candidate in candidates:
        if candidate.strategy_id in known:
            continue
        register_strategy(candidate, path, conditions_path)
        written += 1
    return written
