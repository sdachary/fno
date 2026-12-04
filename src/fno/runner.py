"""Bind a registered candidate to the real backtest engine (G2).

The engine stays the single decision path: this module supplies its arguments
from the candidate's metadata and the caller's config, then returns its own
metrics. No indicator maths, costs or fills are reimplemented here. Fixture
runner is for wiring tests only and is never research evidence.
"""

from __future__ import annotations

from typing import Any, Callable

from fno import backtest
from fno.strategy import Strategy

# Every key the engine accepts that a candidate may override. An unknown key is
# refused rather than passed through, so a typo cannot silently become a default.
PARAMETER_KEYS = (
    "stop_pct", "target_inr", "half_spread", "slippage", "symbol",
    "min_volume", "bypass_gate", "max_hold_sessions",
)


def backtest_runner(
    *,
    sessions: list[dict[str, Any]],
    conditions: dict[str, Any],
    risk_inr: float,
    lot_timeline: list[dict[str, Any]],
    capital_inr: float,
    defaults: dict[str, Any],
) -> Callable[[Strategy], dict[str, Any]]:
    """Build a runner over the shared engine; missing config fails closed."""
    unknown = set(defaults) - set(PARAMETER_KEYS)
    if unknown:
        raise ValueError("unknown runner parameter: " + ", ".join(sorted(unknown)))
    missing = [key for key, value in defaults.items() if value is None]
    if missing:
        raise ValueError("unconfigured: " + ", ".join(sorted(missing)))

    def run(strategy: Strategy) -> dict[str, Any]:
        unknown_candidate = set(strategy.parameters) - set(PARAMETER_KEYS)
        if unknown_candidate:
            raise ValueError("unknown runner parameter: " + ", ".join(sorted(unknown_candidate)))
        arguments = dict(defaults)
        arguments.update(strategy.parameters)
        result = backtest.run_backtest(
            sessions=sessions,
            conditions=conditions,
            risk_inr=risk_inr,
            lot_timeline=lot_timeline,
            capital_inr=capital_inr,
            **arguments,
        )
        return result["metrics"]

    return run


def fixture_runner(strategy: Strategy) -> dict[str, Any]:
    """Deterministic FAKE metrics for loop-wiring tests. Never evidence.

    A numeric parameter outside [1, 2] yields a negative expectancy so the
    sensitivity and feedback stages are exercised; everything else passes.
    """
    values = [v for v in strategy.parameters.values()
              if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if all(1 <= v <= 2 for v in values):
        expectancy = 10.0
    else:
        expectancy = -5.0
    return {
        "net_expectancy": expectancy,
        "closed_trades": 30,
        "trading_days": 50,
        "hit_rate_pct": 50.0 if expectancy > 0 else 0.0,
    }
