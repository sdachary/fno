"""Paper ledger: what a trade would actually have cost, after slippage and charges.

A signal's paper P&L is only evidence if the fill is realistic. Three things sit
between the signal and the number, and this module applies all three rather than
letting a backtest assume the mid-price:

1. **You pay the ask, not the mid.** A long option is bought lifted, so entry
   fills at `ask + slippage`. Selling hits the bid, so the exit fills at
   `bid - slippage`. Booking the mid would book a spread you cannot capture, and
   on a INR 800 option a few points of spread is a large slice of the target.
2. **Charges are a round trip, not a fraction.** Brokerage is flat per order, so
   it is charged twice and does not shrink with a small position. The rest scale
   with premium. This is why the owner was told to avoid trades targeting under
   about INR 150 net.
3. **The lot size is whatever was in force on the day, not today's.** NIFTY was
   75, then 50, then 25 over the backtest window. Using today's size for a 2022
   trade misprices every cost by up to 3x, so the lot is resolved from the
   derived timeline and a date it does not cover is refused rather than guessed.

The charge rates below are the ones already documented in `GUARDRAILS.md`; they
reproduce the documented ~INR 49 round trip on an INR 800 position, which is
checked in the tests. They are discounts/retail defaults, not a broker
statement, so a real account's contract notes win over these.

`max_loss_inr` is the honest figure for a long option: the premium paid plus the
charges to get in and out. It is the risk the position-sizing rules are
supposed to bound, so it is computed from the fill rather than from the
INR 800 target, which is a decision and not a limit.
"""

from __future__ import annotations

from datetime import date
from math import isfinite
from typing import Any

# Charge rates come from config/trading.toml (KAN-198). They are read once at
# import so callers keep a plain constant API, but no rate is a code literal.
from . import trading  # noqa: E402

_CONFIG = trading.load_trading()
BROKERAGE_PER_ORDER = trading.require(_CONFIG, "charges.brokerage_per_order_inr")
STT_SELL_PCT = trading.require(_CONFIG, "charges.stt_sell_pct")
EXCHANGE_PCT = trading.require(_CONFIG, "charges.exchange_pct")
STAMP_BUY_PCT = trading.require(_CONFIG, "charges.stamp_buy_pct")
GST_PCT = trading.require(_CONFIG, "charges.gst_pct")


def round_trip_charges(
    entry_premium: float, exit_premium: float, lot: int
) -> dict[str, float]:
    """Break down every rupee of cost for one round trip.

    Returns the components and a `total`, because a ledger that reports only a
    total cannot be checked against a broker statement when it disagrees.
    """
    _check_premium("entry_premium", entry_premium)
    _check_premium("exit_premium", exit_premium)
    _check_lot(lot)

    buy_turnover = entry_premium * lot
    sell_turnover = exit_premium * lot
    brokerage = BROKERAGE_PER_ORDER * 2
    stt = STT_SELL_PCT / 100 * sell_turnover
    exchange = EXCHANGE_PCT / 100 * (buy_turnover + sell_turnover)
    stamp = STAMP_BUY_PCT / 100 * buy_turnover
    gst = GST_PCT / 100 * (brokerage + stt + exchange + stamp)
    return {
        "brokerage": brokerage,
        "stt": stt,
        "exchange": exchange,
        "stamp": stamp,
        "gst": gst,
        "total": brokerage + stt + exchange + stamp + gst,
    }


def settle(
    *,
    entry_ask: float,
    exit_bid: float,
    lot: int,
    slippage: float,
    symbol: str | None = None,
    trade_date: str | None = None,
) -> dict[str, Any]:
    """Price one closed long-option trade and return its ledger row.

    `slippage` is per premium point, not a percentage, because that is the unit
    a trader can actually reason about. It is required rather than defaulted to
    zero: a zero-slippage assumption is not a simplification, it is a claim that
    fills are free.
    """
    _check_premium("entry_ask", entry_ask)
    _check_premium("exit_bid", exit_bid)
    _check_lot(lot)
    if isinstance(slippage, bool) or not isinstance(slippage, (int, float)) or not isfinite(slippage) or slippage < 0:
        raise ValueError("slippage must be a finite number >= 0")

    entry_fill = entry_ask + slippage
    exit_fill = max(exit_bid - slippage, 0.0)
    charges = round_trip_charges(entry_fill, exit_fill, lot)
    gross = (exit_fill - entry_fill) * lot
    # The premium plus the cost of entering and leaving it. A long option cannot
    # lose more than this, which is what makes it the only position shape the
    # risk rules can price in advance.
    max_loss = entry_fill * lot + charges["total"]
    row = {
        "entry_fill": entry_fill,
        "exit_fill": exit_fill,
        "lot": lot,
        "cost_inr": entry_fill * lot,
        "gross_pnl_inr": gross,
        "charges": charges,
        "net_pnl_inr": gross - charges["total"],
        "max_loss_inr": max_loss,
    }
    if symbol is not None:
        row["symbol"] = symbol
    if trade_date is not None:
        row["date"] = trade_date
    return row


def settle_on(
    timeline: list[dict[str, Any]],
    symbol: str,
    trade_date: str,
    **kwargs: Any,
) -> dict[str, Any]:
    """`settle` with the lot size resolved from the derived timeline.

    Refuses a date the timeline does not cover. A guess there would misprice
    every cost silently, and a missing lot is the one input that cannot be
    defaulted.
    """
    from .nse import lot_size_on

    day = date.fromisoformat(trade_date)
    lot = lot_size_on(timeline, symbol, day)
    if lot is None:
        raise ValueError(
            f"no lot size in force for {symbol} on {trade_date}; "
            "the derived timeline does not cover this date"
        )
    return settle(lot=lot, symbol=symbol, trade_date=trade_date, **kwargs)


def _check_premium(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite number >= 0")


def _check_lot(lot: int) -> None:
    if isinstance(lot, bool) or not isinstance(lot, int) or lot < 1:
        raise ValueError("lot must be a positive integer")
