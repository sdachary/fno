"""Oracle-backed storage for the research cycle (append-only audit tables).

The cycle logic in fno.cycle is shared; this module only supplies a CycleStore
that reads and writes Oracle instead of local JSONL files.
"""

from __future__ import annotations

from typing import Any, Callable

from fno import oracle
from fno.cycle import CycleStore
from fno.strategy import Strategy


def _as_strategy(row: dict[str, Any]) -> Strategy:
    return Strategy(
        strategy_id=row["strategy_id"],
        indicator_names=tuple(row["indicator_names"]),
        parameters=row["parameters"],
        config_version=row.get("config_version", ""),
        parent_id=row.get("parent_id"),
        status=row.get("status", "idea"),
        created_at=row.get("created_at", ""),
    )


def oracle_store(conn: Any) -> CycleStore:
    """Build a CycleStore backed by the four audit tables in oracle_schema.sql."""
    from dataclasses import asdict

    def load() -> list[Strategy]:
        return [_as_strategy(row) for row in oracle.load_json(conn, "strategies")]

    def register(strategy: Strategy) -> None:
        if any(s.strategy_id == strategy.strategy_id for s in load()):
            raise ValueError("duplicate strategy_id: " + strategy.strategy_id)
        oracle.append_json(
            conn, "strategies", strategy_id=strategy.strategy_id,
            config_version=strategy.config_version, payload=asdict(strategy),
        )

    def run_experiments(
        strategies: list[Strategy],
        runner: Callable[[Strategy], dict[str, Any]],
        cycle_id: str,
    ) -> list[dict[str, Any]]:
        done = {r["experiment_id"] for r in oracle.load_json(conn, "research_runs")}
        rows: list[dict[str, Any]] = []
        for strategy in strategies:
            experiment_id = f"{strategy.strategy_id}@{strategy.config_version}"
            if experiment_id in done:
                continue
            row: dict[str, Any] = {
                "experiment_id": experiment_id, "strategy_id": strategy.strategy_id,
                "config_version": strategy.config_version, "cycle_id": cycle_id,
                "status": "ok", "result": {},
            }
            try:
                result = runner(strategy)
                if not isinstance(result, dict):
                    raise ValueError("runner must return a dict")
                row["result"] = result
            except Exception as exc:
                row["status"] = "error"
                row["error"] = str(exc)
            oracle.append_json(
                conn, "research_runs", cycle_id=cycle_id, experiment_id=experiment_id,
                strategy_id=strategy.strategy_id, status=row["status"], payload=row,
            )
            rows.append(row)
        return rows

    def record_weakness(findings: list[dict[str, Any]], cycle_id: str) -> None:
        for finding in findings:
            oracle.append_json(conn, "weakness", cycle_id=cycle_id,
                               strategy_id=finding.get("strategy_id", ""), payload=finding)

    def record_feedback(signals: list[dict[str, Any]], cycle_id: str) -> None:
        for signal in signals:
            oracle.append_json(conn, "feedback", cycle_id=cycle_id,
                               signal=signal.get("signal", ""),
                               strategy_id=signal.get("strategy_id", ""), payload=signal)

    def apply_feedback(signals: list[dict[str, Any]]) -> tuple[list[Strategy], list[str]]:
        parents = {s.strategy_id: s for s in load()}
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
                blocked.append("investigate_data blocked " + sid)
                continue
            if kind not in ("retune_candidate", "drop_candidate"):
                continue
            params = signal.get("variant_parameters") if kind == "retune_candidate" else parent.parameters
            if not isinstance(params, dict) or not params:
                blocked.append("unconfigured: variant_parameters for " + sid)
                continue
            suffix = f"{kind}-{len([c for c in children if c.parent_id == sid]) + 1}"
            child = Strategy(
                strategy_id=f"{sid}-{suffix}", indicator_names=parent.indicator_names,
                parameters=params, config_version=parent.config_version,
                parent_id=sid,
                status="candidate" if kind == "retune_candidate" else "rejected",
            )
            register(child)
            children.append(child)
        return children, blocked

    return CycleStore(
        load_strategies=load,
        register=register,
        run_experiments=run_experiments,
        record_weakness=record_weakness,
        record_feedback=record_feedback,
        apply_feedback=apply_feedback,
        total_runs=lambda: len(oracle.load_json(conn, "research_runs")),
    )
