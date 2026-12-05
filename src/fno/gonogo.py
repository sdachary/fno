"""Phase 4 go/no-go evaluation.

Brier score, reliability curve, and random-entry control for the label set.
This costs a day and gates the entire model line. If the answer is no,
no choice of model helps — and that is learned before the Fyers window
is spent, not after.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import labels, models
from .contract import DEFAULT_TARGET_INR


@dataclass
class GoNoGoResult:
    """Result of the go/no-go evaluation."""
    should_proceed: bool
    brier_score: float
    reliability: list[dict[str, float]]
    random_entry_brier: float
    n_labels: int
    reason: str


def compute_brier_score(
    predictions: list[float],
    outcomes: list[int],
) -> float:
    """Brier score: mean squared error of probabilistic predictions.

    Lower is better. 0 = perfect, 0.25 = random coin flip, 1 = perfectly wrong.
    """
    if not predictions:
        return 1.0
    return sum((p - o) ** 2 for p, o in zip(predictions, outcomes)) / len(predictions)


def compute_reliability_curve(
    predictions: list[float],
    outcomes: list[int],
    n_bins: int = 10,
) -> list[dict[str, float]]:
    """Reliability curve (calibration plot) data.

    Bins predictions into n_bins and computes the observed frequency in each bin.
    Perfect calibration: observed_frequency == bin_center for all bins.
    """
    if not predictions:
        return []

    bins = defaultdict(lambda: {"pred_sum": 0.0, "obs_sum": 0, "count": 0})

    for p, o in zip(predictions, outcomes):
        bin_idx = min(int(p * n_bins), n_bins - 1)
        bins[bin_idx]["pred_sum"] += p
        bins[bin_idx]["obs_sum"] += o
        bins[bin_idx]["count"] += 1

    result = []
    for i in range(n_bins):
        b = bins[i]
        if b["count"] == 0:
            continue
        bin_center = (i + 0.5) / n_bins
        result.append({
            "bin": i,
            "bin_center": bin_center,
            "pred_mean": b["pred_sum"] / b["count"],
            "obs_frequency": b["obs_sum"] / b["count"],
            "count": b["count"],
        })

    return result


def evaluate_go_no_go(
    label_set: list[dict[str, Any]],
    horizon: str = "h1",
    brier_threshold: float = 0.25,  # must beat random (0.25)
    min_labels: int = 50,
    predictions: list[float] | None = None,
) -> GoNoGoResult:
    """Run the go/no-go evaluation on a label set.

    Args:
        label_set: Output from labels.build_labels()
        horizon: Which horizon to evaluate ("h1", "h3", "h5")
        brier_threshold: Maximum Brier score to proceed (default: beat random)
        min_labels: Minimum number of labels required

    Returns:
        GoNoGoResult with decision and metrics
    """
    if len(label_set) < min_labels:
        return GoNoGoResult(
            should_proceed=False,
            brier_score=1.0,
            reliability=[],
            random_entry_brier=1.0,
            n_labels=len(label_set),
            reason=f"Insufficient labels: {len(label_set)} < {min_labels}",
        )

    # Extract outcomes for the chosen horizon; predictions come from the caller.
    outcomes = []

    for entry in label_set:
        if horizon not in entry["labels"]:
            continue
        label = entry["labels"][horizon]
        if label["net_return_inr"] is None:
            continue

        # The question is whether the *net* return is positive. A stop-first
        # label can still settle positive after costs on a wide spread, and a
        # target-first label can settle negative; the book is the truth.
        outcomes.append(1 if label["net_return_inr"] > 0 else 0)

    if not outcomes:
        return GoNoGoResult(
            should_proceed=False,
            brier_score=1.0,
            reliability=[],
            random_entry_brier=1.0,
            n_labels=0,
            reason="No valid labels with outcomes",
        )

    if predictions is None:
        return GoNoGoResult(
            should_proceed=False,
            brier_score=1.0,
            reliability=[],
            random_entry_brier=1.0,
            n_labels=len(label_set),
            reason="unconfigured: predictions (no model output supplied)",
        )
    if len(predictions) != len(outcomes):
        return GoNoGoResult(
            should_proceed=False,
            brier_score=1.0,
            reliability=[],
            random_entry_brier=1.0,
            n_labels=len(outcomes),
            reason=f"predictions ({len(predictions)}) do not match outcomes ({len(outcomes)})",
        )
    for value in predictions:
        if not 0.0 <= value <= 1.0:
            return GoNoGoResult(
                should_proceed=False,
                brier_score=1.0,
                reliability=[],
                random_entry_brier=1.0,
                n_labels=len(outcomes),
                reason="unconfigured: predictions must be probabilities in [0, 1]",
            )

    # Compute Brier score
    brier = compute_brier_score(predictions, outcomes)

    # Compute reliability curve
    reliability = compute_reliability_curve(predictions, outcomes)

    # Random entry control: predict base rate for all
    base_rate = sum(outcomes) / len(outcomes) if outcomes else 0.5
    random_predictions = [base_rate] * len(outcomes)
    random_brier = compute_brier_score(random_predictions, outcomes)

    # Decision: proceed if we beat random entry AND have enough labels
    should_proceed = brier < random_brier and brier < brier_threshold and len(label_set) >= min_labels

    reason_parts = []
    if brier >= random_brier:
        reason_parts.append("Brier score does not beat random entry")
    if brier >= brier_threshold:
        reason_parts.append(f"Brier score {brier:.4f} exceeds threshold {brier_threshold}")
    if len(label_set) < min_labels:
        reason_parts.append(f"Only {len(label_set)} labels, need {min_labels}")

    reason = "; ".join(reason_parts) if reason_parts else "All criteria met"

    return GoNoGoResult(
        should_proceed=should_proceed,
        brier_score=brier,
        reliability=reliability,
        random_entry_brier=random_brier,
        n_labels=len(label_set),
        reason=reason,
    )


def run_baseline_go_no_go(
    sessions: list[dict[str, Any]],
    conditions: dict[str, Any],
    risk_inr: float,
    lot_timeline: list[dict[str, Any]],
    capital_inr: float,
    half_spread: float,
    slippage: float,
    stop_pct: float,
    target_inr: float = DEFAULT_TARGET_INR,
    min_volume: int = 100,
    predictions: list[float] | None = None,
) -> GoNoGoResult:
    """Convenience: build labels and run go/no-go in one call."""
    label_set = labels.build_labels(
        sessions=sessions,
        conditions=conditions,
        risk_inr=risk_inr,
        lot_timeline=lot_timeline,
        capital_inr=capital_inr,
        half_spread=half_spread,
        slippage=slippage,
        stop_pct=stop_pct,
        target_inr=target_inr,
    )
    return evaluate_go_no_go(label_set, predictions=predictions)


def save_go_no_go_result(result: GoNoGoResult, path: str) -> None:
    """Save go/no-go result to JSON file."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w") as f:
        json.dump({
            "should_proceed": result.should_proceed,
            "brier_score": result.brier_score,
            "reliability": result.reliability,
            "random_entry_brier": result.random_entry_brier,
            "n_labels": result.n_labels,
            "reason": result.reason,
        }, f, indent=2)