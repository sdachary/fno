"""Weakness detection: parameter sensitivity (KAN-142).

A candidate is weak when its measured edge depends on one parameter being
exactly right. This module perturbs numeric metadata one parameter at a time and
compares the resulting ``net_expectancy`` against the baseline. It never picks a
trading threshold: the minimum acceptable expectancy is passed in by the caller
(from ``config/policy.toml``), and missing measurements are findings, not
silently-passing checks.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Experimental perturbations of a candidate's metadata, NOT trading rules.
FACTORS = (0.5, 2.0)

REASONS = ("no_edge", "sign_flip", "missing_metric")
WEAKNESS_PATH = Path("data/strategies/weakness.jsonl")


def variants(parameters: dict[str, Any], factors: tuple[float, ...] = FACTORS) -> dict[str, dict[str, Any]]:
    """One-factor-at-a-time perturbations of numeric parameters.

    Booleans and non-numeric values are left alone: doubling a string or a flag
    would manufacture a variant that no engine can run.
    """
    if not isinstance(parameters, dict):
        raise ValueError("unconfigured: parameters")
    for factor in factors:
        if isinstance(factor, bool) or not isinstance(factor, (int, float)) or factor <= 0 or factor == 1:
            raise ValueError("unconfigured: factor")
    out: dict[str, dict[str, Any]] = {}
    for key, value in parameters.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        for factor in factors:
            changed = dict(parameters)
            changed[key] = value * factor
            out[f"{key}x{factor}"] = changed
    return out


def detect_weakness(
    strategy_id: str,
    baseline: dict[str, Any],
    variant_results: dict[str, dict[str, Any]],
    min_expectancy_inr: float,
    variant_parameters: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return append-only-ready findings. Empty means no weakness found."""
    base = baseline.get("net_expectancy")
    if base is None:
        return [{"strategy_id": strategy_id, "reason": "no_edge", "variant": "baseline",
                 "detail": "net_expectancy is missing"}]
    base = float(base)
    findings: list[dict[str, Any]] = []
    if base <= min_expectancy_inr:
        findings.append({"strategy_id": strategy_id, "reason": "no_edge", "variant": "baseline",
                         "detail": f"net_expectancy {base} <= {min_expectancy_inr}"})
    for label, result in sorted(variant_results.items()):
        value = result.get("net_expectancy")
        if value is None:
            findings.append({"strategy_id": strategy_id, "reason": "missing_metric",
                             "variant": label, "detail": "net_expectancy is missing"})
            continue
        value = float(value)
        if base > min_expectancy_inr and value <= min_expectancy_inr:
            findings.append({"strategy_id": strategy_id, "reason": "sign_flip",
                             "variant": label, "detail": f"{base} -> {value}",
                             "variant_parameters": (variant_parameters or {}).get(label, {})})
    return findings


def record_weakness(
    findings: list[dict[str, Any]],
    path: str | Path = WEAKNESS_PATH,
    cycle_id: str = "",
) -> None:
    """Append findings; earlier rows are never rewritten."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).isoformat()
    with p.open("a", encoding="utf-8") as f:
        for finding in findings:
            row = dict(finding)
            row["cycle_id"] = cycle_id
            row["created_at"] = stamp
            f.write(json.dumps(row, sort_keys=True) + "\n")


def load_weakness(path: str | Path = WEAKNESS_PATH) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    with p.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]
