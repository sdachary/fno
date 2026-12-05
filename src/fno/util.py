"""Finite-only numeric comparisons.

NaN is not smaller than, larger than, or equal to anything — every comparison
against it is False. A guard written as `if value < limit: refuse` therefore
*passes* a NaN threshold silently. Every numeric threshold check in this repo
routes through these helpers so a corrupt config can never be read as "fine".
"""

from __future__ import annotations

from math import isfinite
from typing import Any


def finite(value: Any) -> bool:
    """True only for a real int/float that is not bool, NaN or infinity."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(value)
    )


def finite_lt(a: Any, b: Any) -> bool:
    return finite(a) and finite(b) and a < b


def finite_le(a: Any, b: Any) -> bool:
    return finite(a) and finite(b) and a <= b


def finite_gt(a: Any, b: Any) -> bool:
    return finite(a) and finite(b) and a > b


def finite_ge(a: Any, b: Any) -> bool:
    return finite(a) and finite(b) and a >= b


def finite_eq(a: Any, b: Any) -> bool:
    return finite(a) and finite(b) and a == b
