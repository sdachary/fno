"""Config loader for trading assumptions (KAN-198).

No trading number is a literal in Python any more. Every consumer asks for its
value by dotted key; a missing or null value is `Unconfigured`, which the daily
job records as a NO_TRADE reason rather than silently filling in a default.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path("config/trading.toml")


class Unconfigured(ValueError):
    """A trading assumption has no owner-approved value."""

    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__("unconfigured: " + key)


def load_trading(path: str | Path = DEFAULT_PATH) -> dict[str, Any]:
    with open(path, "rb") as f:
        return tomllib.load(f)


def require(config: dict[str, Any], dotted_key: str) -> Any:
    """Read `section.key`; missing section, key, null or NaN all fail closed."""
    section, _, key = dotted_key.partition(".")
    if not section or not key:
        raise Unconfigured(dotted_key)
    value = config.get(section, {}).get(key) if isinstance(config.get(section), dict) else None
    # TOML has no null: a key must be omitted (or left as an empty string) to
    # mean "owner has not decided", which fails closed just like a null gate.
    if value is None or value == "" or (isinstance(value, float) and value != value):
        raise Unconfigured(dotted_key)
    return value


def values(
    config: dict[str, Any], *keys: str
) -> dict[str, Any]:
    """Resolve several dotted keys at once, keyed by their short name."""
    return {key.rpartition(".")[2]: require(config, key) for key in keys}
