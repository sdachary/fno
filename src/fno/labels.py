"""Phase 4 label set builder.

For every archive session where a contract was selected (TAKE), compute the
forward net return at horizons 1, 3, 5 and label whether the stop preceded
the target. The label is the research question: is there any predictable
structure in forward premium returns, net of real costs?

This reuses the existing helpers from backtest.py and the contract
selection from the backtest engine.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import features, gates, nse
from .backtest import (
    _apply_spread,
    _bar_for,
    _expiry_window,
    _levels,
    _num,
    _open_for,
    _within,
    nifty_call_candidates,
    fo_feature_rows,
)
from .contract import DEFAULT_TARGET_INR, NoViableContract, select_contract
from .ledger import settle_on


HORIZONS = (1, 3, 5)  # sessions ahead


def build_labels(
    *,
    sessions: list[dict[str, Any]],
    conditions: dict[str, Any],
    risk_inr: float,
    lot_timeline: list[dict[str, Any]],
    capital_inr: float,
    half_spread: float,
    slippage: float,
    stop_pct: float,
    target_inr: float = DEFAULT_TARGET_INR,
    min_volume: int = nse.LOT_MIN_VOLUME,
    symbol: str = "NIFTY",
) -> list[dict[str, Any]]:
    """Walk sessions, select contract when gate passes, and record labels.

    Returns a list of dicts, one per session where a contract was selected:
    {
        "date": "YYYY-MM-DD",
        "contract": {...},
        "features": {...},
        "labels": {
            "h1": {"stop_first": bool, "net_return_inr": float | None, "exit_reason": str},
            "h3": {"stop_first": bool, "net_return_inr": float | None, "exit_reason": str},
            "h5": {"stop_first": bool, "net_return_inr": float | None, "exit_reason": str},
        }
    }

    Sessions where the gate refuses or no viable contract exists are skipped
    (they produce no label).
    """
    labels: list[dict[str, Any]] = []

    for idx, session in enumerate(sessions):
        day = session["date"]
        day_iso = day.isoformat()

        # Build call chain for this session
        chain = nifty_call_candidates(session["rows"], day)
        if not chain:
            continue

        # DTE from nearest expiry within configured window
        window = _expiry_window(conditions)
        in_window = [c["dte"] for c in chain if _within(c["dte"], window)]
        nearest = min(in_window, default=None)
        if nearest is None:
            continue

        # Compute features
        computed = features.compute(
            session["index"],
            option_rows=fo_feature_rows(session["rows"]),
            day=day,
            expiry=day + timedelta(days=nearest),
        )

        # Gate check
        try:
            gates.evaluate_or_raise(computed, conditions)
        except gates.NoTrade:
            continue

        # Apply spread
        _apply_spread(chain, half_spread)

        # Lot size
        lot = nse.lot_size_on(lot_timeline, symbol, day)
        if lot is None:
            continue

        # Contract selection
        try:
            chosen = select_contract(
                chain,
                lot=lot,
                risk_inr=risk_inr,
                slippage=slippage,
                target_inr=target_inr,
                stop_pct=stop_pct,
                min_volume=min_volume,
            )
        except NoViableContract:
            continue

        # Entry price (next session open + half_spread). The last session has
        # no successor: it can never be entered, so skip it explicitly.
        if not session.get("next_rows"):
            continue
        entry_open = _open_for(session["next_rows"], chosen)
        if entry_open is None:
            continue
        entry_ask = entry_open + half_spread

        # Sizing at real entry price
        sizing = settle_on(
            lot_timeline,
            symbol,
            day_iso,
            entry_ask=entry_ask,
            exit_bid=entry_open,
            slippage=slippage,
        )
        if sizing["max_loss_inr"] > risk_inr:
            continue

        # Now walk forward for each horizon
        contract = chosen
        entry_fill = sizing["entry_fill"]

        # Record label for this session
        label_entry: dict[str, Any] = {
            "date": day_iso,
            "contract": {
                "expiry": contract["expiry"],
                "strike": contract["strike"],
                "right": contract["right"],
                "dte": contract["dte"],
                "volume": contract["volume"],
                "entry_fill": entry_fill,
                "entry_ask": entry_ask,
                "lot": sizing["lot"],
            },
            "features": computed,
            "labels": {},
        }

        for h in HORIZONS:
            # Walk exactly h sessions forward (or until stop/target/expiry)
            cursor = idx + 1
            mark = entry_fill
            bars_left = h
            stop_first = False
            exit_premium = None
            exit_reason = "horizon_close"

            for _ in range(h):
                if cursor >= len(sessions):
                    exit_reason = "open_at_end"
                    break

                session_h = sessions[cursor]
                day_h = session_h["date"]
                expiry = date.fromisoformat(contract["expiry"])

                if day_h > expiry:
                    exit_reason = "expiry_close"
                    break

                bar = _bar_for(session_h["rows"], contract)
                if bar is None:
                    exit_reason = "no_bar"
                    break

                high, low, close = bar
                bars_left -= 1

                entry_fill_ref, stop_premium, target_premium = _levels(sizing, stop_pct, target_inr)

                if low <= stop_premium:
                    stop_first = True
                    exit_premium = stop_premium
                    exit_reason = "stop"
                    break
                if high >= target_premium:
                    stop_first = False
                    exit_premium = target_premium
                    exit_reason = "target"
                    break

                if day_h == expiry:
                    exit_premium = close
                    exit_reason = "expiry_close"
                    break
                if bars_left <= 0:
                    exit_premium = close
                    exit_reason = "horizon_close"
                    break

                mark = close
                cursor += 1

            # Calculate net return
            net_return_inr = None
            if exit_premium is not None:
                settled = settle_on(
                    lot_timeline,
                    symbol,
                    day_iso,
                    entry_ask=entry_ask,
                    exit_bid=exit_premium,
                    slippage=slippage,
                )
                net_return_inr = settled["net_pnl_inr"]

            label_entry["labels"][f"h{h}"] = {
                "stop_first": stop_first,
                "net_return_inr": net_return_inr,
                "exit_reason": exit_reason,
            }

        labels.append(label_entry)

    return labels