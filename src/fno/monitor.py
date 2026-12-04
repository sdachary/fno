"""Monitoring and feedback loop (KAN-143).

Reads the append-only experiment and weakness logs, summarises them and writes
closed-set feedback signals to a third append-only log. It is observation only:
no strategy status is mutated in place and nothing here can publish a trade or
deploy anything. A period with no experiments is reported, not treated as a
healthy period.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fno.experiments import RUNS_PATH, load_runs
from fno.sensitivity import WEAKNESS_PATH, load_weakness

FEEDBACK_PATH = Path("data/experiments/feedback.jsonl")

# Closed sets so a tally cannot silently skip an unknown signal.
RUN_STATUSES = ("ok", "error")
FINDING_TO_SIGNAL = {
    "sign_flip": "retune_candidate",
    "no_edge": "drop_candidate",
    "missing_metric": "investigate_data",
}
SIGNALS = tuple(sorted(set(FINDING_TO_SIGNAL.values()) | {"investigate_data", "no_experiments"}))


def summarize(
    runs: list[dict[str, Any]], findings: list[dict[str, Any]]
) -> dict[str, Any]:
    """Counts and flagged candidates from the two source logs."""
    return {
        "runs": len(runs),
        "ok": sum(1 for r in runs if r.get("status") == "ok"),
        "errors": sum(1 for r in runs if r.get("status") == "error"),
        "unexpected_status": sum(1 for r in runs if r.get("status") not in RUN_STATUSES),
        "findings": len(findings),
        "flagged": sorted({f["strategy_id"] for f in findings}),
    }


def feedback_signals(
    runs: list[dict[str, Any]], findings: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """One signal per observation that needs an owner decision."""
    signals: list[dict[str, str]] = []
    if not runs:
        signals.append({"signal": "no_experiments", "strategy_id": "",
                        "detail": "no experiment rows; nothing can be concluded"})
    for run in runs:
        if run.get("status") == "error":
            signals.append({"signal": "investigate_data",
                            "strategy_id": run.get("strategy_id", ""),
                            "detail": str(run.get("error", "run failed"))})
    for finding in findings:
        signal = FINDING_TO_SIGNAL.get(finding.get("reason"))
        if signal is None:
            signals.append({"signal": "investigate_data",
                            "strategy_id": finding.get("strategy_id", ""),
                            "detail": "unknown finding reason: " + str(finding.get("reason"))})
        else:
            signals.append({"signal": signal,
                            "strategy_id": finding.get("strategy_id", ""),
                            "detail": str(finding.get("detail", "")),
                            "variant_parameters": finding.get("variant_parameters", {})})
    return signals


def record_feedback(
    signals: list[dict[str, str]],
    path: str | Path = FEEDBACK_PATH,
    cycle_id: str = "",
) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).isoformat()
    with p.open("a", encoding="utf-8") as f:
        for signal in signals:
            row = dict(signal)
            row["cycle_id"] = cycle_id
            row["created_at"] = stamp
            f.write(json.dumps(row, sort_keys=True) + "\n")


def monitor_once(
    runs_path: str | Path = RUNS_PATH,
    weakness_path: str | Path = WEAKNESS_PATH,
    feedback_path: str | Path = FEEDBACK_PATH,
    cycle_id: str = "",
) -> dict[str, Any]:
    """One monitoring pass: read, summarise, append feedback, return both."""
    runs = load_runs(runs_path)
    findings = load_weakness(weakness_path)
    summary = summarize(runs, findings)
    signals = feedback_signals(runs, findings)
    record_feedback(signals, feedback_path, cycle_id)
    return {"summary": summary, "signals": signals}
