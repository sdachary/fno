"""Strategy scaffold: identity and metadata for candidate strategies.

This is a registry, not a decision path. It records what a strategy is, which
config version produced it and which candidate it came from, so the later
idea-generation, sensitivity, experiment and validation stages all write to the
same shared record instead of inventing their own.

Hard rules inherited from AGENTS.md:

- paper only: there is no order, execution or live field here;
- fail closed: a row with missing metadata is refused before anything is
  written, and an unknown ``parent_id`` is refused rather than silently
  orphaned;
- append only: a correction is a new row with ``parent_id``, never an edit to
  an earlier row;
- no invented thresholds: ``config_version`` comes from ``conditions.toml``;
  the caller supplies parameters, this module does not supply defaults.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CONDITIONS_PATH = Path("config/conditions.toml")
REGISTRY_PATH = Path("data/strategies/registry.jsonl")

# Lifecycle of a *candidate*, not a trade decision. Closed set so a typo cannot
# be written into the registry and quietly disappear from every later report.
STATUSES = ("idea", "candidate", "adopted", "rejected")


@dataclass
class Strategy:
    """One append-only strategy record."""

    strategy_id: str
    indicator_names: tuple[str, ...]
    parameters: dict[str, Any]
    config_version: str = ""
    parent_id: str | None = None
    status: str = "idea"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def load_config_version(path: str | Path = CONDITIONS_PATH) -> str:
    """Read config_version from conditions.toml; fail closed if absent."""
    with open(path, "rb") as f:
        version = tomllib.load(f).get("config_version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("unconfigured: config_version")
    return version


def _validate(strategy: Strategy, known_ids: set[str]) -> None:
    reasons: list[str] = []
    if not isinstance(strategy.strategy_id, str) or not strategy.strategy_id.strip():
        reasons.append("strategy_id")
    if not strategy.config_version.strip():
        reasons.append("config_version")
    if not strategy.indicator_names or any(
        not isinstance(name, str) or not name.strip() for name in strategy.indicator_names
    ):
        reasons.append("indicator_names")
    if not isinstance(strategy.parameters, dict):
        reasons.append("parameters")
    if strategy.status not in STATUSES:
        reasons.append("status")
    if reasons:
        raise ValueError("unconfigured: " + ", ".join(reasons))
    if strategy.strategy_id in known_ids:
        raise ValueError("duplicate strategy_id: " + strategy.strategy_id)
    if strategy.parent_id is not None and strategy.parent_id not in known_ids:
        raise ValueError("unknown parent_id: " + strategy.parent_id)


def _to_row(strategy: Strategy) -> dict[str, Any]:
    row = asdict(strategy)
    row["indicator_names"] = list(strategy.indicator_names)
    return row


def _from_row(row: dict[str, Any]) -> Strategy:
    return Strategy(
        strategy_id=row["strategy_id"],
        indicator_names=tuple(row["indicator_names"]),
        parameters=row["parameters"],
        config_version=row["config_version"],
        parent_id=row["parent_id"],
        status=row["status"],
        created_at=row["created_at"],
    )


def load_strategies(path: str | Path = REGISTRY_PATH) -> list[Strategy]:
    """Read the registry in write order. A malformed row is a hard error."""
    p = Path(path)
    if not p.exists():
        return []
    strategies: list[Strategy] = []
    with p.open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                strategies.append(_from_row(json.loads(line)))
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"invalid strategy row at line {line_no}: {exc}") from exc
    return strategies


def register_strategy(
    strategy: Strategy,
    path: str | Path = REGISTRY_PATH,
    conditions_path: str | Path = CONDITIONS_PATH,
) -> None:
    """Append one validated strategy row. Never rewrites an existing row."""
    if not strategy.config_version:
        strategy = replace(strategy, config_version=load_config_version(conditions_path))
    known_ids = {s.strategy_id for s in load_strategies(path)}
    _validate(strategy, known_ids)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_to_row(strategy), sort_keys=True) + "\n")
