"""Settle open paper trades against the archived option chain.

Append-only by construction: a settlement is a NEW book row that points at its
entry, never an edit of the entry row. The exit rules are the backtest's own
(`backtest._exit_for`), so a paper trade and a simulated trade cannot end
differently on the same bar. An entry with no following bar stays open — there
is no honest exit to record until the chain says one happened.
"""

from __future__ import annotations

from typing import Any

from . import backtest, ledger


def _contract(identifier: str) -> dict[str, Any]:
    expiry, strike, right = identifier.rsplit(" ", 2)
    return {"expiry": expiry, "strike": float(strike), "right": right}


def settle_open_positions(
    book: list[dict[str, Any]],
    sessions: list[dict[str, Any]],
    *,
    stop_pct: float,
    target_inr: float,
    slippage: float,
) -> list[dict[str, Any]]:
    """Return settlement rows for open entries that have an exit bar.

    `sessions` is the same shape `backtest.run_backtest` walks: one record per
    session with a `date` and that session's `rows`. The caller supplies it so
    this function never reads the network or a local archive.
    """
    by_date = {str(session["date"]): i for i, session in enumerate(sessions)}
    settled = {row.get("settlement_of") for row in book if row.get("settlement_of")}
    closes: list[dict[str, Any]] = []
    for entry in book:
        if entry.get("action") != "TAKE" or entry.get("net_pnl_inr") is not None:
            continue
        contract_id = entry.get("contract") or entry.get("system_contract")
        identifier = f"{entry['date']}|{contract_id}"
        if identifier in settled:
            continue
        index = by_date.get(entry["date"])
        if index is None or index + 1 >= len(sessions):
            continue  # no successor bar: the trade is still open
        contract = _contract(contract_id)
        sizing = {"entry_fill": entry["entry_fill"], "lot": entry["lot"]}
        reason, exit_bid = backtest._exit_for(
            sessions[index + 1]["rows"], contract, sizing, stop_pct, target_inr
        )
        if reason in ("no_next_bar", "no_bar"):
            continue  # an absent price is not an exit
        paid = ledger.settle(
            entry_ask=entry["entry_fill"] - slippage,
            exit_bid=exit_bid,
            lot=entry["lot"],
            slippage=slippage,
            symbol="NIFTY",
            trade_date=entry["date"],
        )
        closes.append({
            "date": entry["date"],
            "provenance": "system",
            "suggestion": "NO_TRADE",
            "action": "NONE",
            "config_version": entry.get("config_version"),
            "net_pnl_inr": paid["net_pnl_inr"],
            "settlement_of": identifier,
            "exit_reason": reason,
            "ledger": paid,
        })
    return closes
