"""Contract selector: which strike, which expiry, and what the risk actually is.

The policy sets a per-trade risk limit in rupees. For a long option the risk *is*
the maximum loss, which is not the same thing as what the position costs, and
that difference is the reason this module exists.

A position costing exactly the INR 800 limit has a maximum loss of INR 849.18,
because the round trip costs about INR 49 more on top of the premium. So sizing
to the ticket cost overshoots the stated limit by 6% on every trade. This module
sizes so the maximum loss fits the limit, which is what `max_affordable_premium`
solves for. The owner should know that rather than discover it as a rule
violation later: at the current 0.85% / INR 850 limit the affordable premium on a
NIFTY lot of 25 is INR 32.03 with no slippage and INR 31.53 with 0.5 of slippage
charged. Slippage is why the second number is the one to plan against - it is
asserted to be free by defaulting it to zero, which is the assumption that makes
a paper backtest lie.

Two other choices are made here rather than left to the caller, because both come
from evidence already in this repo:

- **Volume, not open interest, is the liquidity test.** The INR 450-1,000 band
  carries higher median OI than the band above it on median volume of 36
  contracts a day. Open interest in a strike nobody transacts is not liquidity,
  so a candidate below the volume floor is rejected however deep its OI.
- **The closest-to-the-money affordable contract wins.** A INR 200 position needs
  a 225% gain to reach a INR 450 target, which forces a far out-of-the-money
  strike that must rise 2.25x. The owner's own note calls that a lottery ticket
  rather than a system. Taking the highest affordable premium minimises the move
  required, and it lands in the liquid band instead of the deep one.

`stop_pct` and `target_inr` are required arguments rather than defaults. The stop
rule belongs to the Phase 4 starter set and the target is an owner decision; this
module prices a choice, it does not invent a strategy.
"""

from __future__ import annotations

from typing import Any

from .ledger import settle
from . import util

# The target is in rupees because the plan is denominated in rupees, not in
# percent. Every number comes from config/trading.toml (KAN-198).
from . import trading  # noqa: E402

_CONFIG = trading.load_trading()
DEFAULT_TARGET_INR = trading.require(_CONFIG, "selector.default_target_inr")
MIN_NET_INR = trading.require(_CONFIG, "selector.min_net_inr")
MIN_DTE = trading.require(_CONFIG, "execution.dte_min")
MAX_DTE = trading.require(_CONFIG, "execution.dte_max")


class NoViableContract(LookupError):
    """No candidate survived the filters.

    A lookup error rather than a bare ValueError because the caller renders this
    as the "No trade" state, and the reason is the whole content of that state.
    `reasons` says which filter emptied the set.
    """

    def __init__(self, reasons: dict[str, int]) -> None:
        self.reasons = reasons
        super().__init__(
            "no viable contract; rejected by filter: "
            + ", ".join(f"{k}={v}" for k, v in sorted(reasons.items()))
        )


def select_contract(
    candidates: list[dict[str, Any]],
    *,
    lot: int,
    risk_inr: float,
    slippage: float,
    target_inr: float = DEFAULT_TARGET_INR,
    stop_pct: float,
    min_dte: int = MIN_DTE,
    max_dte: int = MAX_DTE,
    min_volume: int,
    min_net_inr: float = MIN_NET_INR,
    stop_slippage: float | None = None,
) -> dict[str, Any]:
    """Choose one contract and price its full risk, or raise `NoViableContract`.

    Each candidate needs `strike`, `expiry`, `dte`, `right`, `bid`, `ask` and
    `volume`; a candidate's own `lot` (published by the exchange) overrides
    the `lot` argument. Bids and asks rather than a single price, because a
    long option is bought lifted and sold into the bid, and booking the mid
    books a spread nobody can capture.
    """
    _check_pct("stop_pct", stop_pct)
    if stop_slippage is None:
        stop_slippage = slippage
    if not util.finite_ge(stop_slippage, 0):
        raise ValueError("stop_slippage must be a finite number >= 0")
    if not isinstance(min_dte, int) or not isinstance(max_dte, int) or min_dte < 0 or max_dte < min_dte:
        raise ValueError("dte bounds must be integers with 0 <= min_dte <= max_dte")
    if not util.finite_gt(risk_inr, 0):
        raise ValueError("risk_inr must be a finite positive number")
    if not util.finite_ge(min_volume, 0):
        raise ValueError("min_volume must be a finite number >= 0")

    scored = []
    rejected = {
        "outside_expiry_window": 0,
        "illiquid": 0,
        "max_loss_over_limit": 0,
        "target_under_net_floor": 0,
    }
    for c in candidates:
        c_lot = c.get("lot") or lot
        if not (min_dte <= c["dte"] <= max_dte):
            rejected["outside_expiry_window"] += 1
            continue
        if c["volume"] < min_volume:
            rejected["illiquid"] += 1
            continue

        row = settle(
            entry_ask=c["ask"],
            exit_bid=c["bid"],
            lot=c_lot,
            slippage=slippage,
        )
        # The limit bounds the maximum loss, not the ticket cost. A long option
        # can go to zero, so the premium plus the round trip is the number the
        # risk rules have to be able to price.
        if row["max_loss_inr"] > risk_inr:
            rejected["max_loss_over_limit"] += 1
            continue

        target_premium = row["entry_fill"] + target_inr / c_lot
        net_at_target = (
            (target_premium - row["entry_fill"]) * c_lot - row["charges"]["total"]
        )
        if net_at_target < min_net_inr:
            rejected["target_under_net_floor"] += 1
            continue

        stop_premium = row["entry_fill"] * (1 - stop_pct)
        stop_row = settle(
            entry_ask=c["ask"],
            exit_bid=stop_premium,
            lot=c_lot,
            slippage=stop_slippage,
        )
        scored.append(
            {
                "contract": f"{c['expiry']} {c['strike']} {c['right']}",
                "strike": c["strike"],
                "expiry": c["expiry"],
                "dte": c["dte"],
                "right": c["right"],
                "volume": c["volume"],
                "entry_fill": row["entry_fill"],
                "lot": c_lot,
                "cost_inr": row["cost_inr"],
                "stop_premium": stop_premium,
                "stop_loss_inr": stop_row["net_pnl_inr"] * -1,
                "target_premium": target_premium,
                "gross_target_inr": target_inr,
                "net_target_inr": net_at_target,
                # The move the option itself has to make, which is the lottery
                # risk: a cheap strike needs a far larger percentage gain.
                "required_move_pct": 100 * target_inr / row["cost_inr"],
                "max_loss_inr": row["max_loss_inr"],
                "charges": row["charges"],
            }
        )

    if not scored:
        raise NoViableContract(rejected)

    # Highest affordable premium wins: the closest to the money, so the smallest
    # percentage move needed to reach the target. Ties go to the nearer expiry,
    # which has less time to decay against a long premium.
    best = max(scored, key=lambda r: (r["entry_fill"], -r["dte"]))
    best["rejected"] = rejected
    return best


def max_affordable_premium(risk_inr: float, lot: int, slippage: float = 0.0) -> float:
    """The most expensive premium whose total loss still fits `risk_inr`.

    Exposed separately because this is the number the sizing discussion actually
    turns on, and it depends on the lot size in force, so it changes with the
    date. It is solved rather than derived from a formula, so it stays correct if
    the charge rates are ever revised.
    """
    low, high = 0.0, risk_inr / lot
    for _ in range(60):
        mid = (low + high) / 2
        row = settle(entry_ask=mid, exit_bid=mid, lot=lot, slippage=slippage)
        if row["max_loss_inr"] <= risk_inr:
            low = mid
        else:
            high = mid
    return low


def _check_pct(name: str, value: float) -> None:
    if not util.finite_gt(value, 0) or not util.finite_lt(value, 1):
        raise ValueError(f"{name} must be a finite number in (0, 1)")
