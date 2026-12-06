"""One canonical session shape for the decision path (KAN-196).

Backtest and the daily job used to assemble features and the option chain
separately, so the same date could be read two different ways. Both now call
`build_session`, which reads the chain, the DTE window and the features once.
Entry timing still belongs to the caller: a backtest fills at the next session's
open, the daily job at the live ask. Everything before that is shared.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fno import features, flux


def build_session(
    day: date,
    *,
    index_bars: list[dict[str, Any]],
    rows: list[dict[str, str]],
    next_rows: list[dict[str, str]] | None = None,
    conditions: dict[str, Any],
    index_changes: list[float] | None = None,
) -> dict[str, Any]:
    """Read one session once: chain, DTE window and every feature."""
    # Lazy import: backtest imports this module, so importing it at module load
    # would be circular. By call time it is fully initialised.
    from fno.backtest import _expiry_window, _within, fo_feature_rows, nifty_call_candidates

    chain = nifty_call_candidates(rows, day)
    window = _expiry_window(conditions)
    in_window = [c["dte"] for c in chain if _within(c["dte"], window)]
    nearest = min(in_window, default=None)
    computed = features.compute(
        index_bars,
        index_changes=index_changes,
        option_rows=fo_feature_rows(rows),
        day=day,
        expiry=day + timedelta(days=nearest) if nearest is not None else None,
    )
    reading = flux.compute_flux(computed, conditions)
    computed["flux_direction"] = reading["direction"]
    computed["flux_momentum_score"] = reading["momentum_score"]
    return {
        "date": day,
        "index": index_bars,
        "rows": rows,
        "next_rows": next_rows or [],
        "chain": chain,
        "nearest_dte": nearest,
        "features": computed,
    }
