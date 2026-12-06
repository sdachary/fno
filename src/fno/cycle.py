"""One research cycle: evaluate → critique → monitor → learn (G1).

This is the missing circulation between the six task modules. Every stage writes
to the same append-only logs and the next stage reads those logs, so a cycle can
be replayed and audited. It only proposes paper candidates; it never publishes,
deploys or trades. Candidate growth is bounded only by the number of numeric
parameters for now — a research budget belongs in config before production use.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Callable

from fno import learning, monitor, promotion, sensitivity
from fno.experiments import RUNS_PATH, load_runs, run_experiments
from fno.sensitivity import FACTORS, WEAKNESS_PATH
from fno.strategy import (
    CONDITIONS_PATH,
    REGISTRY_PATH,
    Strategy,
    load_strategies,
    register_strategy,
)

FEEDBACK_PATH = Path("data/experiments/feedback.jsonl")


def run_cycle(
    runner: Callable[[Strategy], dict[str, Any]],
    *,
    strategies_path: str | Path = REGISTRY_PATH,
    runs_path: str | Path = RUNS_PATH,
    weakness_path: str | Path = WEAKNESS_PATH,
    feedback_path: str | Path = FEEDBACK_PATH,
    conditions_path: str | Path = CONDITIONS_PATH,
    min_expectancy_inr: float,
    factors: tuple[float, ...] = FACTORS,
    cycle_id: str | None = None,
    control_runner: Callable[[Strategy], dict[str, Any]] | None = None,
    research_path: str | Path = promotion.RESEARCH_PATH,
) -> dict[str, Any]:
    """Run one closed loop and return its audit summary."""
    if not callable(runner):
        raise ValueError("unconfigured: runner")
    cid = cycle_id or uuid.uuid4().hex[:12]

    strategies = load_strategies(strategies_path)
    known_ids = {s.strategy_id for s in strategies}
    # Rejected rows are audit records, not candidates: they are never re-run.
    runnable = [s for s in strategies if s.status in ("idea", "candidate")]
    baseline_runs = run_experiments(runnable, runner, runs_path, cid)
    by_id = {s.strategy_id: s for s in runnable}

    findings: list[dict[str, Any]] = []
    promotions: list[dict[str, Any]] = []
    # Accumulate across all baselines: only the last candidate's variants were
    # previously visible to monitoring.
    variant_runs: list[dict[str, Any]] = []
    variant_count = 0
    blocked: list[str] = []
    config = promotion.load_research(research_path)
    for run in baseline_runs:
        strategy = by_id[run["strategy_id"]]
        if run["status"] != "ok":
            continue  # the error already becomes an investigate_data signal

        # Promotion is never implicit: a candidate needs a random-entry
        # control and a declared significance threshold before it can be
        # believed. Missing either blocks with a reason.
        try:
            alpha = promotion.require(config, "promotion.alpha")
            floor = promotion.require(config, "promotion.min_candidates_for_correction")
        except promotion.Unconfigured as exc:
            blocked.append(str(exc))
        else:
            if control_runner is None:
                blocked.append("unconfigured: random_control")
            else:
                control = control_runner(strategy)
                passed, reasons = promotion.evaluate_promotion(
                    expectancy=run["result"].get("net_expectancy"),
                    random_expectancy=control.get("net_expectancy"),
                    p_value=control.get("p_value"),
                    n_candidates=len(baseline_runs),
                    min_expectancy_inr=min_expectancy_inr,
                    alpha=alpha, correction_floor=floor,
                )
                promotions.append({"strategy_id": strategy.strategy_id,
                                   "promoted": passed, "reasons": reasons})
                if not passed:
                    blocked.extend(f"{strategy.strategy_id}: {r}" for r in reasons)

        variants = sensitivity.variants(strategy.parameters, factors)
        if not variants:
            continue
        children: list[Strategy] = []
        for label, parameters in sorted(variants.items()):
            child_id = f"{strategy.strategy_id}-sens-{label}"
            if child_id in known_ids:
                continue
            child = Strategy(
                strategy_id=child_id,
                indicator_names=strategy.indicator_names,
                parameters=parameters,
                config_version=strategy.config_version,
                parent_id=strategy.strategy_id,
                status="candidate",
            )
            register_strategy(child, strategies_path, conditions_path)
            known_ids.add(child_id)
            children.append(child)
            variant_count += 1
        if not children:
            continue
        variant_runs.extend(run_experiments(children, runner, runs_path, cid))
        results = {r["strategy_id"].rsplit("-sens-", 1)[-1]: r["result"]
                   for r in variant_runs if r["status"] == "ok"}
        findings.extend(sensitivity.detect_weakness(
            strategy.strategy_id, run["result"], results, min_expectancy_inr, variants
        ))
    if findings:
        sensitivity.record_weakness(findings, weakness_path, cid)

    cycle_runs = baseline_runs + variant_runs
    signals = monitor.feedback_signals(cycle_runs, findings)
    monitor.record_feedback(signals, feedback_path, cid)
    learned, learn_blocked = learning.apply_feedback(signals, strategies_path, conditions_path)
    blocked.extend(learn_blocked)

    return {
        "cycle_id": cid,
        "evaluated": len(baseline_runs),
        "variants": variant_count,
        "findings": findings,
        "signals": signals,
        "children": [c.strategy_id for c in learned],
        "promotions": promotions,
        "blocked": blocked,
        "total_runs": len(load_runs(runs_path)),
    }
