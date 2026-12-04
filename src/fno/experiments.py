"""Experiment automation (KAN-144).

Runs a batch of registered candidate strategies through an injected runner and
appends one row per attempt to an audit log. The runner is a callable, so this is
fully offline and reusable by tests, the backtest harness and a future CLI — no
subprocess, network or order path lives here. A failed attempt is recorded, not
hidden, and does not stop the remaining candidates.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fno.strategy import REGISTRY_PATH, Strategy, load_strategies

RUNS_PATH = Path("data/experiments/runs.jsonl")


def experiment_id(strategy: Strategy) -> str:
    """One run per (candidate, config version) — a re-run is a new version."""
    return f"{strategy.strategy_id}@{strategy.config_version}"


def load_runs(path: str | Path = RUNS_PATH) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    with p.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def run_experiments(
    strategies: list[Strategy],
    runner: Callable[[Strategy], dict[str, Any]],
    path: str | Path = RUNS_PATH,
    cycle_id: str = "",
) -> list[dict[str, Any]]:
    """Append one row per new candidate and return only the rows written."""
    if not callable(runner):
        raise ValueError("unconfigured: runner")
    done = {row["experiment_id"] for row in load_runs(path)}
    stamp = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        for strategy in strategies:
            eid = experiment_id(strategy)
            if eid in done:
                continue
            row: dict[str, Any] = {
                "experiment_id": eid,
                "strategy_id": strategy.strategy_id,
                "config_version": strategy.config_version,
                "status": "ok",
                "result": {},
                "cycle_id": cycle_id,
                "created_at": stamp,
            }
            try:
                result = runner(strategy)
                if not isinstance(result, dict):
                    raise ValueError("runner must return a dict of measurements")
                row["result"] = result
            except Exception as exc:  # one bad candidate must not hide the rest
                row["status"] = "error"
                row["error"] = str(exc)
            f.write(json.dumps(row, sort_keys=True) + "\n")
            rows.append(row)
    return rows


def run_registered(
    runner: Callable[[Strategy], dict[str, Any]],
    strategies_path: str | Path = REGISTRY_PATH,
    runs_path: str | Path = RUNS_PATH,
) -> list[dict[str, Any]]:
    """Batch-run every registered candidate that has not been run yet."""
    return run_experiments(load_strategies(strategies_path), runner, runs_path)
