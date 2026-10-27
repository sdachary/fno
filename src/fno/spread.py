"""Defined-risk credit spreads: the seller's side of the same option book.

The long-premium model was rejected on measurement, not preference. Over 865
sessions it produced 75 trades, a 0% hit rate against a breakeven near 9.7%, and
a gate that scored no better than a random-entry control (-93.87 against -94.7).
The cause was geometric rather than procedural: the winner had to travel a median
9.3x further than the loser, because a 3% stop sat 0.22-0.95 premium points from
entry while a INR 200 target sat 2.67-8.00 points away. No entry rule fixes a
payoff that lopsided, and retuning the frozen stop or target would only move the
ratio, not the problem.

Selling a spread inverts the ratio instead of tuning it. The trade profits when
the underlying finishes below the short strike, which is most of the time, and
loses when price rallies through the long strike, which is rare and bounded by
the width. Breakeven falls to roughly the reciprocal of the payoff ratio, and —
the property long premium never had — the maximum loss is knowable before entry,
which is what `guardrails` needs in order to price a position in advance.

Two things this module refuses to do, both learned from Phase 3:

  * It does not treat a win rate as a result. A credit spread wins most of the
    time by construction, so the number that decides this strategy is net
    expectancy after charges, and whether it survives a worse fill assumption.
  * It does not get to choose its own parameters after seeing the answer. The
    defaults below are declared here, before the run, because a spread backtest
    has enough free knobs — strike distance, width, credit floor, cost — to
    produce a reassuring number for almost any conclusion.

Both rights live in this module rather than in a mirrored copy. A put credit
spread differs from a call credit spread in exactly two places — the strike
direction, and which side of the index a leg's intrinsic value sits on — and two
places is not enough to justify 400 duplicated lines. The first draft of the put
version was a copy, and the copy was missing the entry quotes the cost stress
re-prices from, which is the sort of drift a copy produces and a parameter
cannot.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from . import backtest, ledger
from .nse import lot_size_on

# --- Pre-declared parameters. Set before the run, not chosen after it. --------

#: Short strike this far out of the money — above spot for a call, below it for
#: a put. Selling at-the-money has the most gamma and the least premium per unit
#: of risk, which is the worst of both; 2% out of the money is the standard retail
#: credit-spread placement.
DEFAULT_OTM_PCT = 0.02

#: Width in index points. NIFTY strikes step by 50, so 300 is six strikes — a
#: wide, forgiving spread that pays well on a credit.
DEFAULT_WIDTH_POINTS = 300.0

#: The credit must be at least this fraction of the width.
#:
#: This filter is the Phase 3 lesson applied rather than repeated. The rejected
#: long model had no equivalent: it took whatever target was set and discovered
#: afterwards that the target was 9x further away than the stop. Refusing a
#: spread whose credit is a rounding error against its width refuses the same
#: unfavourable geometry *before* the trade is taken, which is the only place it
#: can still be refused.
DEFAULT_MIN_CREDIT_FRAC = 0.15

#: Days to expiry accepted. Seven is the shortest weekly that has room to decay;
#: past three weeks the position is carrying directional risk rather than
#: premium, which is the long model again with extra steps.
DEFAULT_DTE_WINDOW = (7, 21)

#: The archive publishes OHLC, volume and open interest per strike but **no
#: bid/ask**. So a credit is not observed, it is computed from closes less an
#: assumed cost per leg. That assumption is the single largest source of error
#: in this module, which is why `COST_STRESS` re-runs everything worse and why a
#: result that only survives at the optimistic cost is reported as not surviving.
DEFAULT_HALF_SPREAD = 2.0

#: Multiplier applied to the assumed cost to test whether the sign of the result
#: depends on the assumption rather than on the market.
COST_STRESS = 1.5


class NoViableSpread(LookupError):
    """No spread in the chain passed the filters, with the reason per filter.

    Carries the per-filter rejection counts so the page can render a no-trade
    state with its reason, the same way `contract.NoViableContract` does. A
    refusal that does not say which filter fired is indistinguishable from a
    broken pipeline.
    """

    def __init__(self, rejections: dict[str, int]) -> None:
        self.rejections = rejections
        super().__init__("no viable credit spread: " + ", ".join(
            f"{k}={v}" for k, v in sorted(rejections.items())
        ))


def _positive(row: dict[str, Any], key: str) -> float | None:
    """A strictly positive number, or None.

    Zero is not a price here. The archive carries rows with OHLC of 0 and only a
    stale CLOSE for long-dated strikes nobody trades, and treating those as real
    quotes produces a chain full of free options.
    """
    try:
        value = float(row[key])
    except (KeyError, TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value if value > 0 else None


def _check_right(right: str) -> str:
    """`"CE"` or `"PE"`, or an exception.

    Not a `getattr(..., default="CE")`. A typo'd right that quietly falls back to
    calls returns an empty chain, which reads as NO_TRADE and blames the market
    for a misspelled argument.
    """
    normalised = (right or "").strip().upper()
    if normalised not in ("CE", "PE"):
        raise ValueError(f"right must be 'CE' or 'PE', not {right!r}")
    return normalised


def nifty_chain(
    rows: list[dict[str, str]], day: Any, right: str = "CE"
) -> dict[str, dict[float, dict[str, Any]]]:
    """The NIFTY option chain for one right, as `{expiry_iso: {strike: leg}}`.

    Three filters, each earned:

      * `SYMBOL == "NIFTY"` and `OPTION_TYP == right`.
      * `INSTRUMENT == "OPTIDX"`. Every bhavcopy also carries three NIFTY
        *futures* rows with `STRIKE_PR = 0` and `OPTION_TYP = "XX"`. Filtering on
        the option type alone happens to exclude them, but a filter that excludes
        futures by accident rather than by intent is one edit away from a strike
        of zero entering a spread.
      * volume > 0, which drops the long-dated strikes that carry a stale close
        and near-zero open interest.
    """
    right = _check_right(right)
    chain: dict[str, dict[float, dict[str, Any]]] = {}
    for row in rows:
        if (row.get("SYMBOL") or "").strip() != "NIFTY":
            continue
        if (row.get("INSTRUMENT") or "").strip() != "OPTIDX":
            continue
        if (row.get("OPTION_TYP") or "").strip().upper() != right:
            continue
        try:
            expiry = datetime.strptime(row["EXPIRY_DT"], "%d-%b-%Y").date()
            strike = float(row["STRIKE_PR"])
        except (KeyError, TypeError, ValueError):
            continue
        volume = _positive(row, "CONTRACTS")
        close = _positive(row, "CLOSE")
        if volume is None or close is None:
            continue
        chain.setdefault(expiry.isoformat(), {})[strike] = {
            "expiry": expiry.isoformat(),
            "strike": strike,
            "open": _positive(row, "OPEN"),
            "high": _positive(row, "HIGH"),
            "low": _positive(row, "LOW"),
            "close": close,
            # `SETTLE_PR` is NOT the option's settlement price. It is the
            # *underlying's* settlement, stamped identically onto every option row
            # in the file — verified on 14-Jan-2021, where all 98 expiring NIFTY
            # calls from K=14000 to K=15000 carry SETTLE_PR = 14595.6, the index,
            # while their closes run 591.85 down to 0.05.
            #
            # Reading it as an option premium is silently catastrophic rather than
            # loud: both legs settle to the same number, so the spread's expiry
            # value is always zero, every trade books as a full-credit winner, and
            # STT gets charged on a ~INR 14,600 premium. That produced a confident
            # +INR 745 expectancy from a shape that is not actually profitable.
            #
            # So the option's expiry valuation is its own `CLOSE` on the expiry
            # session, which is the last price the exchange published for it, and
            # the underlying's settlement is kept separately so `settle_spread` can
            # check the valuation against a bound.
            "settle": close,
            "settle_source": "close",
            "index_settle": _positive(row, "SETTLE_PR"),
            "volume": int(volume),
            "open_int": int(_positive(row, "OPEN_INT") or 0),
            "dte": (expiry - day).days if hasattr(day, "year") else None,
        }
    return chain


def choose_expiry(
    chain: dict[str, dict[float, dict[str, Any]]], day: Any, dte_window: tuple[int, int]
) -> str | None:
    """The nearest expiry with at least `dte_window[0]` days left.

    Nearest, not furthest: a credit spread collects premium by *time passing*, so
    the nearest acceptable expiry is the one whose thesis is decay rather than
    direction. Ties cannot happen because expiries are distinct dates.
    """
    lo, hi = dte_window
    eligible: list[tuple[int, str]] = []
    for expiry_iso, legs in chain.items():
        if not legs:
            continue
        sample = next(iter(legs.values()))
        dte = sample.get("dte")
        if dte is None:
            try:
                dte = (datetime.strptime(expiry_iso, "%Y-%m-%d").date() - day).days
            except (TypeError, ValueError):
                continue
        if lo <= dte <= hi:
            eligible.append((dte, expiry_iso))
    if not eligible:
        return None
    return min(eligible)[1]


def select_credit_spread(
    legs: dict[float, dict[str, Any]],
    spot: float,
    *,
    lot: int,
    right: str = "CE",
    otm_pct: float = DEFAULT_OTM_PCT,
    width_points: float = DEFAULT_WIDTH_POINTS,
    min_credit_frac: float = DEFAULT_MIN_CREDIT_FRAC,
    half_spread: float = DEFAULT_HALF_SPREAD,
) -> dict[str, Any]:
    """Pick the short/long pair, or raise `NoViableSpread` saying why not.

    The short strike is the first strike the market offers that is genuinely out
    of the money — the lowest at or above `spot * (1+otm_pct)` for a call, the
    highest at or below `spot * (1-otm_pct)` for a put. The long strike is then
    `width_points` further out and must actually exist in the chain; a spread
    whose wing is not quoted is not a tradeable spread.
    """
    right = _check_right(right)
    rejections: dict[str, int] = {}
    if not legs:
        raise NoViableSpread({"empty_chain": 1})
    if lot <= 0:
        raise ValueError("lot must be positive")

    # One sign, and it carries the whole difference between the two rights:
    # a call's short strike and wing are above spot, a put's are below.
    if right == "CE":
        target = spot * (1.0 + otm_pct)
        strikes = sorted(legs)
        short_strikes = [s for s in strikes if s >= target]
        if not short_strikes:
            raise NoViableSpread({"no_strike_above_target": len(strikes)})
        short = short_strikes[0]
    else:
        target = spot * (1.0 - otm_pct)
        strikes = sorted(legs, reverse=True)
        short_strikes = [s for s in strikes if s <= target]
        if not short_strikes:
            raise NoViableSpread({"no_strike_below_target": len(strikes)})
        short = short_strikes[0]
    long_strike = short + width_points if right == "CE" else short - width_points
    if long_strike not in legs:
        raise NoViableSpread({"no_wing_at_width": 1})

    short_leg, long_leg = legs[short], legs[long_strike]
    # Two legs, two crossings. The credit is what the archive implies, less the
    # cost of actually getting both fills.
    credit_gross = short_leg["close"] - long_leg["close"]
    credit = credit_gross - 2.0 * half_spread

    if credit <= 0:
        rejections["credit_not_positive"] = 1
    elif credit / width_points < min_credit_frac:
        rejections["credit_below_floor"] = 1
    else:
        rejections["ok"] = 1
    if len(rejections) > 1 or "ok" not in rejections:
        raise NoViableSpread(rejections)

    width = abs(long_strike - short)
    max_loss_points = width - credit
    # The four fills, recorded because `settle_spread` charges them and a charge
    # it cannot reconstruct is a charge it cannot itemise.
    short_entry = short_leg["close"] - half_spread
    long_entry = long_leg["close"] + half_spread
    charges = _charges(
        short_entry=short_entry,
        short_exit=short_leg["settle"],
        long_entry=long_entry,
        long_exit=long_leg["settle"],
        lot=lot,
    )
    return {
        "right": right,
        "expiry": short_leg["expiry"],
        "short_strike": short,
        "long_strike": long_strike,
        "width_points": width,
        "credit_points": credit,
        "credit_gross_points": credit_gross,
        "credit_inr": credit * lot,
        "short_entry": short_entry,
        "long_entry": long_entry,
        # The un-costed quotes, kept so the same selection can be re-priced at a
        # different assumed cost without being re-selected. Comparing expectancy
        # across two cost assumptions while the cost also changes which spreads
        # clear the credit floor compares two portfolios, not one strategy.
        "short_close": short_leg["close"],
        "long_close": long_leg["close"],
        # The number the risk rules have to bound, and the reason a spread is a
        # shape the guardrails can accept at all. The exit charges are estimated
        # from today's settlement prices, which is a proxy rather than a fact —
        # recorded as `max_loss_is_estimate` below so nobody reads it as exact.
        "max_loss_points": max_loss_points,
        "max_loss_inr": max_loss_points * lot + charges["total"],
        "max_loss_is_estimate": True,
        "entry_charges_inr": charges["total"],
        "short_settle": short_leg["settle"],
        "long_settle": long_leg["settle"],
        "index_settle": short_leg.get("index_settle"),
        "short_settle_source": short_leg["settle_source"],
        "long_settle_source": long_leg["settle_source"],
        "short_volume": short_leg["volume"],
        "long_volume": long_leg["volume"],
        "lot": lot,
    }


def _charges(
    *, short_entry: float, short_exit: float, long_entry: float, long_exit: float, lot: int
) -> dict[str, float]:
    """Charges for four orders: sell the short, buy the long, close both.

    The short leg's arguments are passed to `round_trip_charges` **swapped**, and
    that is not a typo. That function assumes the position is opened by buying
    and closed by selling, so it puts STT on its `exit_premium` and stamp duty on
    its `entry_premium`. A short leg is the reverse — you sell first, paying STT,
    and buy back later, paying stamp — so the sell price has to arrive in the
    exit slot. Getting this backwards understates a short leg's cost by moving
    INR 0.125% of premium and 0.015% of premium between the two, which is small
    enough to survive a review and large enough to matter against a credit.
    """
    short_side = ledger.round_trip_charges(short_exit, short_entry, lot)
    long_side = ledger.round_trip_charges(long_entry, long_exit, lot)
    total = short_side["total"] + long_side["total"]
    return {
        "short_leg": short_side["total"],
        "long_leg": long_side["total"],
        "total": total,
    }


def reprice(spread: dict[str, Any], half_spread: float) -> dict[str, Any]:
    """Re-price one already-selected spread at a different assumed cost.

    The cost stress has to be applied to a *fixed* set of spreads. Re-running the
    selection at a wider cost is a different test: a wider cost pushes the
    marginal spreads under the credit floor, so they drop out, the survivors look
    better, and the stressed expectancy rises — which is a selection artefact
    dressed up as robustness. Holding the trade set fixed is the only way the
    stressed number answers the question it is supposed to answer, which is
    whether the *same* trades survive a worse fill.
    """
    priced = dict(spread)
    priced["short_entry"] = spread["short_close"] - half_spread
    priced["long_entry"] = spread["long_close"] + half_spread
    credit_gross = spread["short_close"] - spread["long_close"]
    priced["credit_gross_points"] = credit_gross
    priced["credit_points"] = credit_gross - 2.0 * half_spread
    priced["credit_inr"] = priced["credit_points"] * spread["lot"]
    priced["max_loss_points"] = spread["width_points"] - priced["credit_points"]
    return priced


class ImplausibleSettlement(ValueError):
    """A leg was valued at more than the underlying it is a claim on.

    A call cannot be worth more than the index it settles against. This exists
    because the archive's `SETTLE_PR` column is the underlying's settlement
    rather than the option's, and using it as a premium does not crash — it books
    every trade as a winner. The bound turns that class of mistake into an
    exception instead of a confident wrong number.
    """


def _check_plausible(
    name: str, value: float, strike: float, index_settle: float | None, right: str = "CE"
) -> None:
    """Refuse a valuation the option cannot reach at expiry.

    The bound is intrinsic value, not simply the index. A deep in-the-money call
    settles at index minus strike, which is far below the index, so a premium
    stamped with the index level is caught here. Bounding by the index alone is
    not enough: the real fault produces a value exactly *equal* to the index, so
    any tolerance that admits it also admits the mistake.

    A put's intrinsic is the mirror image, `strike - index`, and it has to be
    computed from the right. Using the call formula on a put leg bounds it by a
    number that is negative for every strike above the index, i.e. by zero — so
    every out-of-the-money put leg would be refused as implausible, and the put
    backtest would report "no trades" instead of an answer.
    """
    if value < 0:
        raise ImplausibleSettlement(f"{name} settled at {value}, which is negative")
    if index_settle is None:
        return
    if _check_right(right) == "CE":
        intrinsic = max(0.0, index_settle - strike)
    else:
        intrinsic = max(0.0, strike - index_settle)
    # A last trade on expiry day can carry a little residual time value, so the
    # bound is loose by a small fraction rather than exact.
    slack = max(2.0, 0.005 * index_settle)
    if value > intrinsic + slack:
        raise ImplausibleSettlement(
            f"{name} (K={strike:.0f}) settled at {value:.2f} against an underlying "
            f"of {index_settle:.2f}, whose intrinsic value is {intrinsic:.2f}; "
            f"a {right.lower()} cannot be worth more than that at expiry"
        )


def settle_spread(spread: dict[str, Any]) -> dict[str, Any]:
    """Close a spread at its expiry prices.

    The expiry valuation is each leg's own last published close on the expiry
    session, not `SETTLE_PR` — that column is the underlying's, as documented on
    `nifty_chain`. Four orders are charged: sell the short and buy the wing
    on entry, then buy the short back and sell the wing at expiry.

    `right` is read strictly, not defaulted to `"CE"`. A put spread that lost its
    right would settle with the call formula, whose sign is inverted, so every
    trade would book the whole credit as profit — the exact failure the call
    test had to fix. A KeyError is the honest outcome.
    """
    right = _check_right(spread["right"])
    lot = spread["lot"]
    index_settle = spread.get("index_settle")
    _check_plausible("short leg", spread["short_settle"], spread["short_strike"], index_settle, right)
    _check_plausible("long leg", spread["long_settle"], spread["long_strike"], index_settle, right)
    expiry_value = _expiry_spread_value(spread)
    gross_points = spread["credit_points"] - expiry_value
    charges = _charges(
        short_entry=spread["short_entry"],
        short_exit=spread["short_settle"],
        long_entry=spread["long_entry"],
        long_exit=spread["long_settle"],
        lot=lot,
    )
    return {
        "expiry_value_points": expiry_value,
        "gross_points": gross_points,
        "gross_pnl_inr": gross_points * lot,
        "charges": charges,
        "charges_inr": charges["total"],
        "net_pnl_inr": gross_points * lot - charges["total"],
        "lot": lot,
    }


def run_spread_backtest(
    sessions: list[dict[str, Any]],
    lot_timeline: list[dict[str, Any]],
    *,
    capital_inr: float = 100000.0,
    half_spread: float = DEFAULT_HALF_SPREAD,
    max_concurrent: int = 1,
    risk_cap_inr: float | None = None,
    right: str = "CE",
    **select_kwargs: Any,
) -> dict[str, Any]:
    """Sell one credit spread at a time, hold each to its own expiry.

    **Entering at the same session's close is deliberate, and it is not
    lookahead.** The rejected long model had to enter at T+1's open because it
    used intraday stop and target logic. This strategy holds to expiry and never
    looks at an intrabar price, so it can be entered on the published close of
    the session that produced the decision — a price available at 15:30, which is
    four hours before the daily job runs. Entering on the decision session's own
    close is therefore the *more* realistic of the two conventions, and it is
    also the only one that does not require day T+1 to still quote the strikes
    day T selected, which is a real failure mode near expiry.

    `risk_cap_inr` refuses any spread whose maximum loss exceeds the cap and
    counts it as a refusal rather than skipping it silently. It exists because
    the owner's frozen policy is INR 850 a trade and a 300-point NIFTY spread at
    lot 75 cannot fit inside that; whether *any* spread in this archive fits is a
    question worth answering with rejections rather than with arithmetic done in
    my head.
    """
    right = _check_right(right)
    by_date = {s["date"].isoformat(): s for s in sessions}
    # Pulled out of `select_kwargs` once, not popped per session: a `pop` inside
    # the loop would use the default on the first pass and the caller's value on
    # every later one, which is the kind of bug that only shows up as a slightly
    # wrong number nobody questions.
    dte_window = select_kwargs.pop("dte_window", DEFAULT_DTE_WINDOW)
    spreads: list[dict[str, Any]] = []
    refusals: dict[str, int] = {}
    trades: list[dict[str, Any]] = []
    open_position: dict[str, Any] | None = None
    concurrent = 0

    for session in sessions:
        day = session["date"]
        day_iso = day.isoformat()
        chain = nifty_chain(session["rows"], day, right)

        # Settle anything that expired on or before today, using the expiry
        # session's own settlement prices.
        if open_position is not None and day_iso >= open_position["expiry"]:
            expiry_session = by_date.get(open_position["expiry"])
            if expiry_session is not None:
                expiry_chain = nifty_chain(
                    expiry_session["rows"], expiry_session["date"], right
                )
                legs = expiry_chain.get(open_position["expiry"], {})
                short_leg = legs.get(open_position["short_strike"])
                long_leg = legs.get(open_position["long_strike"])
                if short_leg is not None and long_leg is not None:
                    settled = dict(open_position)
                    settled["short_settle"] = short_leg["settle"]
                    settled["long_settle"] = long_leg["settle"]
                    # The expiry session's own underlying settlement, so the
                    # plausibility bound has something to check against.
                    settled["index_settle"] = short_leg.get("index_settle")
                    try:
                        result = settle_spread(settled)
                    except ImplausibleSettlement as exc:
                        # A leg valued above the index is a data fault, not a
                        # trade. Counting it either way would put a fabricated
                        # P&L into the sample.
                        refusals["implausible_settlement"] = (
                            refusals.get("implausible_settlement", 0) + 1
                        )
                        open_position = None
                        concurrent = 0
                        continue
                    trades.append(
                        {
                            "action": "TAKE",
                            "date": open_position["entry_date"],
                            "exit_date": day_iso,
                            # The expiry settlement travels with the trade so it
                            # can be re-priced at a different fill assumption
                            # without re-reading the archive. Re-pricing from the
                            # stored *entry* quotes instead would settle every
                            # spread at its own entry value, which makes the cost
                            # stress look like a total loss — a number that is
                            # entirely an artefact of where the settle came from.
                            "short_settle": short_leg["settle"],
                            "long_settle": long_leg["settle"],
                            "index_settle": short_leg.get("index_settle"),
                            "net_pnl_inr": result["net_pnl_inr"],
                            "gross_pnl_inr": result["gross_pnl_inr"],
                            "charges_inr": result["charges_inr"],
                            "credit_inr": open_position["credit_inr"],
                            "max_loss_inr": open_position["max_loss_inr"],
                            "short_strike": open_position["short_strike"],
                            "long_strike": open_position["long_strike"],
                            "width_points": open_position["width_points"],
                            "expiry": open_position["expiry"],
                            "hold_sessions": open_position["hold_sessions"],
                        }
                    )
                else:
                    refusals["expiry_legs_missing"] = refusals.get("expiry_legs_missing", 0) + 1
            else:
                refusals["expiry_session_absent"] = refusals.get("expiry_session_absent", 0) + 1
            open_position = None
            concurrent = 0

        if concurrent >= max_concurrent:
            continue

        spot = None
        index_bars = session.get("index") or []
        if index_bars:
            try:
                spot = float(index_bars[-1]["close"])
            except (KeyError, TypeError, ValueError):
                spot = None
        if spot is None or spot <= 0:
            refusals["no_index_close"] = refusals.get("no_index_close", 0) + 1
            continue

        lot = lot_size_on(lot_timeline, "NIFTY", day)
        if lot is None:
            refusals["no_lot_size"] = refusals.get("no_lot_size", 0) + 1
            continue

        expiry_iso = choose_expiry(chain, day, dte_window)
        if expiry_iso is None:
            refusals["no_expiry_in_window"] = refusals.get("no_expiry_in_window", 0) + 1
            continue

        try:
            spread = select_credit_spread(
                chain[expiry_iso],
                spot,
                lot=lot,
                right=right,
                half_spread=half_spread,
                **select_kwargs,
            )
        except NoViableSpread as exc:
            for reason, count in exc.rejections.items():
                if reason == "ok":
                    continue
                refusals[reason] = refusals.get(reason, 0) + count
            continue

        if risk_cap_inr is not None and spread["max_loss_inr"] > risk_cap_inr:
            refusals["max_loss_over_cap"] = refusals.get("max_loss_over_cap", 0) + 1
            continue

        spread["entry_date"] = day_iso
        spread["hold_sessions"] = 0
        open_position = spread
        concurrent += 1
        spreads.append(spread)

    # Anything still open at the end of the archive has no settlement price, so
    # it books no P&L. Counting it would mean inventing an exit.
    if open_position is not None:
        spreads.pop()

    for spread in spreads:
        spread["hold_sessions"] = sum(
            1
            for s in sessions
            if spread["entry_date"] <= s["date"].isoformat() <= spread["expiry"]
        )

    return {
        "metrics": backtest.metrics(trades, capital_inr),
        "trades": trades,
        "spreads": spreads,
        "refusals": refusals,
        "sessions": len(sessions),
    }


def _expiry_spread_value(spread: dict[str, Any]) -> float:
    """What the spread is worth at expiry, in premium points.

    A credit spread cannot be worth more than its width and cannot be worth less
    than zero, and the archive's settlement prices are its own legs, so this is a
    subtraction rather than a model.

    The subtraction is `short - long` for **both** rights, and that is worth
    stating because it looks asymmetric and is not. The short leg is always the
    one nearer the money: a call spread's short strike is the lower of the two, a
    put spread's is the higher. A put's value rises with its strike, a call's
    falls, so `value(short) >= value(long)` either way and the net liability is
    always the difference. Getting clever with a per-right branch here is how a
    put backtest ends up booking the whole credit on every trade.
    """
    return max(0.0, spread["short_settle"] - spread["long_settle"])

