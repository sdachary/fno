"""Validation before deployment (KAN-141).

This is a gate, not a deployer: it answers "may we proceed?" and never flips a
live flag, publishes a page or places an order. All thresholds come from
``config/policy.toml``. A missing book, an invalid policy or a module that does
not compile blocks the answer — there is no silent pass when evidence is absent.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

from fno.books import system_metrics
from fno.guardrails import load_policy, validate_policy

POLICY_PATH = Path("config/policy.toml")
BOOK_PATH = Path("data/paper/book.jsonl")


def load_book(path: str | Path = BOOK_PATH) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError("unconfigured: book")
    with p.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def check_config_version(
    book: list[dict[str, Any]], conditions_path: str | Path
) -> list[str]:
    """Refuse a counted window whose rows came from another config version."""
    with open(conditions_path, "rb") as f:
        current = tomllib.load(f).get("config_version")
    if not current:
        return ["unconfigured: config_version"]
    book_versions = {r.get("config_version") for r in book}
    foreign = sorted(v for v in book_versions if v != current)
    if foreign:
        return [f"config_version mismatch: book has {foreign}, config has {current}"]
    return []


def check_syntax(root: str | Path = Path(".")) -> list[str]:
    """Compile every shipped Python module; a syntax error is a hard reason."""
    base = Path(root)
    files = sorted((base / "src").rglob("*.py")) + sorted((base / "scripts").glob("*.py"))
    reasons: list[str] = []
    for path in files:
        try:
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        except (SyntaxError, ValueError, OSError) as exc:
            reasons.append(f"syntax error in {path}: {exc}")
    return reasons


def validate_before_deployment(
    policy_path: str | Path = POLICY_PATH,
    book_path: str | Path = BOOK_PATH,
    root: str | Path = Path("."),
    promotion_results: list[dict[str, Any]] | None = None,
) -> tuple[bool, list[str]]:
    """Return (passed, reasons). Any missing input is a blocking reason."""
    reasons: list[str] = []
    try:
        policy = load_policy(policy_path)
    except (OSError, ValueError) as exc:
        return False, [f"unconfigured: policy ({exc})"]
    ok, policy_reasons = validate_policy(policy)
    reasons.extend(policy_reasons)

    try:
        rows = load_book(book_path)
        metrics = system_metrics(rows)
        reasons.extend(check_config_version(rows, Path(policy_path).parent / "conditions.toml"))
    except (OSError, ValueError, KeyError) as exc:
        reasons.append(f"unconfigured: book ({exc})")
        metrics = None

    if metrics is not None:
        evidence = policy["evidence"]
        if metrics["trading_days"] < evidence["min_trading_days"]:
            reasons.append(
                f"trading days {metrics['trading_days']} < {evidence['min_trading_days']}"
            )
        if metrics["closed_trades"] < evidence["min_closed_trades"]:
            reasons.append(
                f"closed trades {metrics['closed_trades']} < {evidence['min_closed_trades']}"
            )
        floor = policy["expectancy"]["net_min_inr"]
        if metrics["net_expectancy"] is None or metrics["net_expectancy"] <= floor:
            reasons.append(f"net expectancy {metrics['net_expectancy']} <= {floor}")

    if promotion_results is not None:
        for item in promotion_results:
            if not item.get("promoted"):
                reasons.append("promotion blocked for " + str(item.get("strategy_id"))
                               + ": " + ", ".join(item.get("reasons", [])))

    reasons.extend(check_syntax(root))
    return not reasons, reasons
