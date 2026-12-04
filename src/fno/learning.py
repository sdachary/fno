"""Turn monitoring feedback into the next hypothesis (G3).

Append-only by construction: a signal never edits a strategy row. A retune is a
new child with the perturbed parameters and `parent_id`; a drop is a new child
with status `rejected`. `investigate_data` creates nothing and blocks the cycle,
because tuning on a measurement that may be wrong is how a research loop starts
fitting noise.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fno.strategy import CONDITIONS_PATH, REGISTRY_PATH, Strategy, load_strategies, register_strategy


def apply_feedback(
    signals: list[dict[str, Any]],
    strategies_path: str | Path = REGISTRY_PATH,
    conditions_path: str | Path = CONDITIONS_PATH,
) -> tuple[list[Strategy], list[str]]:
    """Return (children registered, blocking reasons). No in-place edits."""
    strategies = load_strategies(strategies_path)
    parents = {s.strategy_id: s for s in strategies}
    counters: dict[str, int] = {}
    children: list[Strategy] = []
    blocked: list[str] = []

    for signal in signals:
        sid = signal.get("strategy_id", "")
        parent = parents.get(sid)
        kind = signal.get("signal")
        if parent is None:
            blocked.append("unknown strategy_id: " + str(sid))
            continue
        if kind == "investigate_data":
            blocked.append("investigate_data blocked " + sid + ": " + str(signal.get("detail", "")))
            continue
        if kind not in ("retune_candidate", "drop_candidate"):
            continue  # no_experiments and future observation-only signals

        counters[sid] = counters.get(sid, 0) + 1
        suffix = f"{kind}-{counters[sid]}"
        if kind == "retune_candidate":
            parameters = signal.get("variant_parameters")
            if not isinstance(parameters, dict) or not parameters:
                blocked.append("unconfigured: variant_parameters for " + sid)
                continue
            status = "candidate"
        else:
            parameters = dict(parent.parameters)
            status = "rejected"

        child = Strategy(
            strategy_id=f"{sid}-{suffix}",
            indicator_names=parent.indicator_names,
            parameters=parameters,
            config_version=parent.config_version,
            parent_id=sid,
            status=status,
        )
        register_strategy(child, strategies_path, conditions_path)
        children.append(child)

    return children, blocked
