"""Rules-only backtest on daily-hold option trades, priced through the real ledger.

This module imports `features`, `gates`, `contract` and `ledger` rather than
reimplementing any of them. That is the whole point of it: a backtest carrying
its own copy of the indicator maths proves nothing about the system that will
run in paper trading, and it is the easiest way in the repository to publish a
flattering number that evaporates on the first live feed. `test_backtest.py`
pins feature equality against `features.compute` on real archive days, so a
divergence here fails the suite rather than quietly flattering the result.

Three things the archive does not contain decide how this is allowed to behave,
and each is a required argument rather than a default:

1. **No bid/ask.** The bhavcopy publishes OHLC and volume only. `half_spread`
   is therefore an assumption, not a measurement, so it is required and there
   is no zero default - a zero spread claims fills are free, which is the same
   error `ledger.settle` refuses to make for slippage. `sweep_spread` exists
   because the honest response to an assumed number is to show the result
   across a range of them rather than pick one and report it as fact.

2. **Entry is the next session's open, never the signal day's close.** The
   signal is computed from the close of day T, so day T's close is already
   history by the time it can act on it. Filling at it would book an edge that
   only exists because the signal was computed from that same price.

3. **The day bar cannot order the target and the stop.** When day T+1's range
   contains both, daily data cannot say which printed first, so the stop is
   assumed to have filled first. This costs the backtest money and is the only
   assumption here that is deliberately pessimistic - the alternative is
   quietly optimistic on exactly the days that decide the result.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from . import features, gates, nse
from .contract import NoViableContract, select_contract
from .ledger import settle_on

# The frozen split. Declared here, before any result was computed, because a
# test window chosen after seeing the numbers is not a test window.
#
# The archive runs 2021-01-04 to 2024-07-05. Split by date rather than by count
# so each window is a contiguous regime rather than an interleaved sample of
# them, which is the only way a window means something about the market.
SPLIT = {
    # The first shared FO/index session in the archive is 2021-01-01, not
    # 2021-01-04, so the earlier start date silently bucketed real sessions as
    # `unassigned`. An unassigned session is data quietly dropped from every
    # window, which is exactly the kind of gap that makes a backtest look
    # cleaner than it is.
    "train": ("2021-01-01", "2022-06-30"),
    "validation": ("2022-07-01", "2023-06-30"),
    "test": ("2023-07-01", "2024-07-05"),
}


def fo_feature_rows(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Normalise bhavcopy rows into the shape `features.compute` reads.

    The two sides disagree on casing: the archive publishes `OPTION_TYP`,
    `OPEN_INT` and `CHG_IN_OI`, while the feature helpers were written against
    `right`, `open_int` and `chg_in_oi`. Without this translation PCR and OI
    change silently return `None`, which fails closed and so looks like correct
    behaviour rather than like a broken join.
    """
    out: list[dict[str, Any]] = []
    for row in rows:
        right = (row.get("OPTION_TYP") or "").strip().upper()
        if right not in {"CE", "PE"}:
            continue
        try:
            out.append(
                {
                    "right": right,
                    "open_int": float(row.get("OPEN_INT") or 0),
                    "chg_in_oi": float(row.get("CHG_IN_OI") or 0),
                    "close": float(row["CLOSE"]),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _num(row: dict[str, str], key: str) -> float | None:
    try:
        value = float(row[key])
    except (KeyError, TypeError, ValueError):
        return None
    return value if value > 0 else None


def nifty_call_candidates(
    rows: list[dict[str, str]], day: date
) -> list[dict[str, Any]]:
    """The day T call chain in the shape `contract.select_contract` reads.

    Bid and ask are synthesised around the close from `half_spread`. Nothing
    here invents a price: the mid is the published close and only the distance
    between bid and ask is assumed, which keeps the assumption visible and
    confined to one argument.
    """
    candidates: list[dict[str, Any]] = []
    for row in rows:
        if (row.get("SYMBOL") or "").strip() != "NIFTY":
            continue
        if (row.get("OPTION_TYP") or "").strip().upper() != "CE":
            continue
        try:
            expiry = datetime.strptime(row["EXPIRY_DT"], "%d-%b-%Y").date()
            strike = float(row["STRIKE_PR"])
        except (KeyError, TypeError, ValueError):
            continue
        close = _num(row, "CLOSE")
        volume = _num(row, "CONTRACTS")
        if close is None or volume is None:
            continue
        candidates.append(
            {
                "expiry": expiry.isoformat(),
                "strike": strike,
                "right": "CE",
                "dte": (expiry - day).days,
                "volume": int(volume),
                "bid": close,
                "ask": close,
                "close": close,
            }
        )
    return candidates


def _apply_spread(
    candidates: list[dict[str, Any]], half_spread: float
) -> list[dict[str, Any]]:
    """Widen each candidate into a bid/ask pair. Mutates and returns `candidates`."""
    for candidate in candidates:
        mid = candidate["close"]
        candidate["bid"] = max(mid - half_spread, 0.0)
        candidate["ask"] = mid + half_spread
    return candidates


def _open_for(rows: list[dict[str, str]], contract: dict[str, Any]) -> float | None:
    """Day T+1's opening print for the contract chosen on day T.

    The strike and expiry are matched rather than a row index, so a chain that
    reorders between sessions still finds the right contract. Returns `None`
    when the contract is absent from the next session, which happens on and
    around expiry; the caller treats that as a trade that could not be entered.
    """
    for row in rows:
        if (row.get("SYMBOL") or "").strip() != "NIFTY":
            continue
        if (row.get("OPTION_TYP") or "").strip().upper() != "CE":
            continue
        try:
            expiry = datetime.strptime(row["EXPIRY_DT"], "%d-%b-%Y").date()
            strike = float(row["STRIKE_PR"])
        except (KeyError, TypeError, ValueError):
            continue
        if (
            expiry.isoformat() == contract["expiry"]
            and abs(strike - contract["strike"]) < 1e-9
        ):
            return _num(row, "OPEN")
    return None


def _iso(day: Any) -> str:
    """Archive bars carry ISO strings, sessions carry dates. Normalise."""
    return day if isinstance(day, str) else day.isoformat()


def _expiry_window(conditions: dict[str, Any]) -> tuple[float, float]:
    """Read the gate's own DTE bounds, defaulting to unbounded when absent."""
    return (
        float(conditions.get("dte_min", float("-inf"))),
        float(conditions.get("dte_max", float("inf"))),
    )


def _within(dte: float, window: tuple[float, float]) -> bool:
    low, high = window
    return low <= dte <= high


def run_backtest(
    *,
    sessions: list[dict[str, Any]],
    conditions: dict[str, Any],
    risk_inr: float,
    lot_timeline: list[dict[str, Any]],
    capital_inr: float,
    half_spread: float,
    slippage: float,
    stop_pct: float,
    target_inr: float = 450.0,
    min_volume: int = nse.LOT_MIN_VOLUME,
    symbol: str = "NIFTY",
    bypass_gate: bool = False,
    max_hold_sessions: int = 1,
) -> dict[str, Any]:
    """Walk the archive day by day and return the system book plus metrics.

    `sessions` is one dict per day with `date`, `index` (growing OHLCV window),
    `rows` (that day's bhavcopy) and `next_rows` (the following session's). The
    caller assembles it because loading the archive takes minutes and the
    engine itself is the part worth testing cheaply.

    Every day produces a row, including the NO_TRADE days, because
    `books.system_metrics` counts trading days as the distinct dates present in
    the book: a book containing only the trades it took would report a
    selective set as though it were the whole window.

    `bypass_gate` exists for the random-entry control. It skips only the gate;
    sizing, affordability, the entry gap check and every exit rule still apply,
    so the control isolates the gate's contribution instead of also discarding
    the risk management that any honest book would keep.

    `max_hold_sessions` is the length of the experiment, not a detail. At 1 the
    position closes on the session after entry and this reproduces the rejected
    Phase 3 result exactly, which is the only way the longer hold can be said to
    have fixed anything. Above 1 a position stays open across sessions, and while
    it is open no new entry is taken: `sessions` are walked in order and a book
    that opened a second position mid-hold would be holding two contracts at once
    against a risk budget sized for one. The sessions an open position spans
    record `HOLD` rows, not `NO_TRADE` — a day the system was in the market is
    not a day it refused, and counting it as a refusal would report discipline
    that never happened.
    """
    trades: list[dict[str, Any]] = []
    refusal_counts: dict[str, int] = {}
    # The position carried between iterations, or None. `entry` is the row to
    # backfill the exit onto, because the book is ordered by decision date: a
    # trade decided on day T must not appear in the book on the day it closed,
    # or every metric that walks the rows in order silently becomes a metric of
    # exit dates.
    open_position: dict[str, Any] | None = None
    # Two different units live in refusals: a gate refuses one *session* per day,
    # while the selector rejects *candidates*, of which a session may hold
    # hundreds. Summing both into one flat dict produced numbers like 797
    # "refused sessions" against 865 days on the archive, which is arithmetically
    # impossible and read as a data problem rather than a unit problem.
    refusal_candidates: dict[str, int] = {}

    def refuse(reason: str, candidates: int = 0) -> None:
        refusal_counts[reason] = refusal_counts.get(reason, 0) + 1
        if candidates:
            refusal_candidates[reason] = refusal_candidates.get(reason, 0) + candidates

    for idx, session in enumerate(sessions):
        day = session["date"]
        day_iso = day.isoformat()
        config_version = conditions.get("config_version", "")
        base = {
            "date": day_iso,
            "provenance": "system",
            "suggestion": "NO_TRADE",
            "action": "NONE",
            "config_version": config_version,
            "net_pnl_inr": None,
        }

        # A session the position is open for belongs to the position, and only
        # once it has closed does the session become eligible to open the next
        # one. The gate is skipped for the same reason the selector is: the
        # risk budget is already committed.
        if open_position is not None:
            pos = open_position
            reason, exit_bid, mark, bars_left = _walk_step(
                sessions,
                pos["cursor"],
                pos["contract"],
                pos["sizing"],
                stop_pct,
                target_inr,
                pos["mark"],
                pos["bars_left"],
            )
            pos["cursor"] += 1
            pos["mark"] = mark
            pos["bars_left"] = bars_left
            # Recorded whatever the outcome: the system was in the market for
            # this session. Dropping the row would shorten the trading year the
            # metrics divide by.
            trades.append(
                {
                    **base,
                    "suggestion": "HOLD",
                    "action": "HOLD",
                    "holding_contract": pos["contract"]["contract"],
                }
            )
            if reason != "holding":
                settled = settle_on(
                    lot_timeline,
                    symbol,
                    pos["entry_date"],
                    entry_ask=pos["entry_ask"],
                    exit_bid=exit_bid,
                    slippage=slippage,
                )
                pos["entry"].update(
                    {
                        "exit_reason": reason,
                        "exit_premium": exit_bid,
                        "hold_sessions": max_hold_sessions - bars_left,
                        "net_pnl_inr": settled["net_pnl_inr"],
                        "cost_inr": settled["cost_inr"],
                        "max_loss_inr": settled["max_loss_inr"],
                        "charges_inr": settled["charges"]["total"],
                    }
                )
                open_position = None
            continue

        chain = nifty_call_candidates(session["rows"], day)
        # DTE belongs to a contract, not to the index, so `compute` can only
        # report it when handed an expiry. The gate needs one value, so the
        # chain's nearest expiry is used; the selector independently re-checks
        # the range per contract, which is the check that binds.
        #
        # Nearest *within* the configured window, not nearest overall. Taking the
        # absolute minimum lets a 0-DTE expiry drag the reported DTE under
        # `dte_min` and refuse the whole session on an expiry day, even though
        # the same chain holds a valid 3-21 DTE contract that passes the very
        # filter doing the refusing.
        window = _expiry_window(conditions)
        in_window = [c["dte"] for c in chain if _within(c["dte"], window)]
        nearest = min(in_window, default=None)
        computed = features.compute(
            session["index"],
            option_rows=fo_feature_rows(session["rows"]),
            day=day,
            expiry=day + timedelta(days=nearest) if nearest is not None else None,
        )

        try:
            if not bypass_gate:
                gates.evaluate_or_raise(computed, conditions)
        except gates.NoTrade as refusal:
            if nearest is None:
                # No expiry in the configured window: the chain holds only
                # out-of-range DTE. That is a real, named no-trade, and
                # reporting it as `missing_data` would blame the data for a
                # policy decision.
                refuse("no_expiry_in_window")
                trades.append({**base, "no_trade_reason": "no_expiry_in_window"})
                continue
            refuse(refusal.reason)
            trades.append({**base, "no_trade_reason": refusal.reason})
            continue

        _apply_spread(chain, half_spread)
        lot = nse.lot_size_on(lot_timeline, symbol, day)
        if lot is None:
            refuse("no_lot_size")
            trades.append({**base, "no_trade_reason": "no_lot_size"})
            continue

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
        except NoViableContract as refusal:
            for reason, count in refusal.reasons.items():
                refuse(f"contract_{reason}", candidates=count)
            trades.append({**base, "no_trade_reason": "no_viable_contract"})
            continue

        entry_open = _open_for(session["next_rows"], chosen)
        if entry_open is None:
            refuse("no_next_session")
            trades.append({**base, "no_trade_reason": "no_next_session"})
            continue

        entry_ask = entry_open + half_spread
        # The affordability check has to run again at the real entry price. The
        # contract was sized on day T's close, and a gap overnight can push it
        # past the risk limit - booking it anyway would mean the backtest's
        # largest losses are precisely the ones the size rule was written to
        # prevent.
        sizing = settle_on(
            lot_timeline,
            symbol,
            day_iso,
            entry_ask=entry_ask,
            exit_bid=entry_open,
            slippage=slippage,
        )
        if sizing["max_loss_inr"] > risk_inr:
            refuse("entry_over_risk")
            trades.append({**base, "no_trade_reason": "entry_over_risk"})
            continue

        entry_row = {
            **base,
            "suggestion": "TAKE",
            "action": "TAKE",
            "system_contract": chosen["contract"],
            "contract": chosen["contract"],
            "entry_open": entry_open,
            "entry_fill": sizing["entry_fill"],
            "lot": sizing["lot"],
            # An open position carries no realised P&L yet. The row is appended
            # now, at its decision date, and backfilled when the hold ends, so
            # `metrics` sees a `None` P&L and correctly refuses to count it as
            # a closed trade while it is still open.
            "exit_reason": "open",
            "exit_premium": None,
            "net_pnl_inr": None,
        }
        trades.append(entry_row)

        if max_hold_sessions > 1:
            open_position = {
                "entry": entry_row,
                "entry_date": day_iso,
                "entry_ask": entry_ask,
                "contract": chosen,
                "sizing": sizing,
                # Entry is at the next session's open, and the daily path exits
                # against that same session's bar, so the walk starts there too.
                # Starting one later would drop the entry day's own range and
                # make every hold strictly weaker than the baseline it is
                # supposed to be compared against.
                "cursor": idx + 1,
                "mark": sizing["entry_fill"],
                "bars_left": max_hold_sessions,
            }
        else:
            exit_reason, exit_premium = _exit_for(
                session["next_rows"], chosen, sizing, stop_pct, target_inr
            )
            settled = settle_on(
                lot_timeline,
                symbol,
                day_iso,
                entry_ask=entry_ask,
                exit_bid=exit_premium,
                slippage=slippage,
            )
            entry_row.update(
                {
                    "exit_reason": exit_reason,
                    "exit_premium": exit_premium,
                    "net_pnl_inr": settled["net_pnl_inr"],
                    "cost_inr": settled["cost_inr"],
                    "max_loss_inr": settled["max_loss_inr"],
                    "charges_inr": settled["charges"]["total"],
                }
            )

    return {
        "trades": trades,
        "metrics": metrics(trades, capital_inr),
        "refusals": refusal_counts,
        "refusal_candidates": refusal_candidates,
    }


def _bar_for(
    rows: list[dict[str, str]], contract: dict[str, Any]
) -> tuple[float, float, float] | None:
    """High, low and close of one contract on one session, or None if unlisted.

    An option stops appearing in the bhavcopy the day after it expires, so a
    missing bar is expected rather than exceptional once a hold runs long
    enough to reach the expiry. That is why the caller decides what a missing
    bar means.
    """
    for row in rows:
        if (row.get("SYMBOL") or "").strip() != "NIFTY":
            continue
        if (row.get("OPTION_TYP") or "").strip().upper() != "CE":
            continue
        try:
            expiry = datetime.strptime(row["EXPIRY_DT"], "%d-%b-%Y").date()
            strike = float(row["STRIKE_PR"])
        except (KeyError, TypeError, ValueError):
            continue
        if (
            expiry.isoformat() == contract["expiry"]
            and abs(strike - contract["strike"]) < 1e-9
        ):
            high = _num(row, "HIGH")
            low = _num(row, "LOW")
            close = _num(row, "CLOSE")
            if high is None or low is None or close is None:
                return None
            return high, low, close
    return None


def _levels(
    sizing: dict[str, Any], stop_pct: float, target_inr: float
) -> tuple[float, float, float]:
    """Entry fill, stop price and target price, all off the real fill.

    The levels are anchored to the entry and never moved. A hold that re-anchors
    them each day is a trailing stop, which is a different strategy with a
    different name; making that change here would let "hold longer" quietly
    become "hold longer and cut losses tighter" and the comparison would be
    against two variables at once.
    """
    entry_fill = sizing["entry_fill"]
    return entry_fill, entry_fill * (1.0 - stop_pct), entry_fill + target_inr / sizing["lot"]


def _exit_for(
    rows: list[dict[str, str]],
    contract: dict[str, Any],
    sizing: dict[str, Any],
    stop_pct: float,
    target_inr: float,
) -> tuple[str, float]:
    """Decide how day T+1 ended: target, stop, or the daily-hold close.

    The target and stop are recomputed against the *actual* entry fill, not the
    day T estimate, because an overnight gap moves both. When the day's range
    contains both, the stop is taken: the daily bar cannot order them, and
    assuming the favourable order would make the one assumption that matters
    most the one least likely to be true.

    `stop_pct` and `target_inr` are passed rather than read from the chosen
    contract, and this function used to hardcode a 3% stop instead. That made
    the stop argument reach `select_contract` but not the exit, so the result
    was byte-identical at every stop from 2% to 25%: a sensitivity check over a
    parameter that was silently ignored reports a flat line, and a flat line
    reads as robustness rather than as a broken wire.
    """
    entry_fill, stop_premium, target_premium = _levels(sizing, stop_pct, target_inr)
    bar = _bar_for(rows, contract)
    if bar is None:
        return "no_next_bar", entry_fill
    high, low, close = bar

    if low <= stop_premium:
        return "stop", stop_premium
    if high >= target_premium:
        return "target", target_premium
    return "hold_close", close


def _walk_step(
    sessions: list[dict[str, Any]],
    idx: int,
    contract: dict[str, Any],
    sizing: dict[str, Any],
    stop_pct: float,
    target_inr: float,
    mark: float,
    bars_left: int,
) -> tuple[str, float, float, int]:
    """Advance an open position by exactly one session.

    Returns `(reason, exit_bid, mark, bars_left)`. `mark` is the last price the
    contract was actually observed at, carried between calls, which is the
    honest number to report when the position is still open when the archive
    runs out — a position the archive ended on is neither a loss nor a profit,
    and quoting either would invent the exit the data never recorded.

    One session per call, not the whole horizon at once. The caller walks
    sessions in order and books one row per session, so a walk that consumed the
    entire horizon inside a single iteration would collapse a multi-day hold
    into one bar and let a new position open on the very next session — the
    multi-day experiment would silently measure the daily one.

    `bars_left` counts down only when a bar was actually read, so the caller can
    recover the number of sessions held as `initial - bars_left` without this
    function having to report it separately.

    The horizon closes on its last bar rather than on the session after it.
    Deferring the close by a session books the exit on a day the position was
    already gone and, worse, keeps the risk budget committed for a session
    after the strategy said it was flat.

    Stop is checked before target on every bar, for the same reason as the
    single-session path: daily bars cannot order the two, and the pessimistic
    order is the one that does not flatter the result.

    An option cannot be held past its expiry, so expiry ends the hold whatever
    `bars_left` says. Without that the walk would run into sessions where the
    contract is not listed and report missing data on a trade that finished.
    """
    entry_fill, stop_premium, target_premium = _levels(sizing, stop_pct, target_inr)
    expiry = date.fromisoformat(contract["expiry"])

    if idx >= len(sessions):
        return "open_at_end", mark, mark, bars_left
    day = sessions[idx]["date"]
    if day > expiry:
        # Cannot exist past expiry; the last observed close is the real price.
        return "expiry_close", mark, mark, bars_left

    bar = _bar_for(sessions[idx]["rows"], contract)
    if bar is None:
        return "no_bar", mark, mark, bars_left
    high, low, close = bar
    bars_left -= 1

    if low <= stop_premium:
        return "stop", stop_premium, stop_premium, bars_left
    if high >= target_premium:
        return "target", target_premium, target_premium, bars_left
    if day == expiry:
        return "expiry_close", close, close, bars_left
    if bars_left <= 0:
        return "horizon_close", close, close, bars_left
    return "holding", mark, close, bars_left


def metrics(trades: list[dict[str, Any]], capital_inr: float) -> dict[str, Any]:
    """Net expectancy, hit rate, drawdown and the worst losing streak.

    Drawdown is measured on the cumulative net P&L curve against paper capital,
    which is the denominator `guardrails` already uses for its percentage
    limits. Measuring it on the P&L curve alone would make a percentage drawdown
    mean something different here than it does in the gate that tests it.
    """
    closed = [t for t in trades if t["action"] == "TAKE" and t["net_pnl_inr"] is not None]
    pnls = [float(t["net_pnl_inr"]) for t in closed]

    equity = capital_inr
    peak = equity
    max_dd = 0.0
    for pnl in pnls:
        equity += pnl
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, 100.0 * (peak - equity) / peak)

    streak = worst = 0
    for pnl in pnls:
        streak = streak + 1 if pnl < 0 else 0
        worst = max(worst, streak)

    wins = [p for p in pnls if p > 0]
    return {
        "trading_days": len({t["date"] for t in trades}),
        "closed_trades": len(closed),
        "net_pnl_inr": sum(pnls),
        "net_expectancy": (sum(pnls) / len(pnls)) if pnls else None,
        "hit_rate_pct": (100.0 * len(wins) / len(pnls)) if pnls else None,
        "max_drawdown_pct": max_dd,
        "worst_losing_streak": worst,
        "total_costs_inr": sum(float(t.get("charges_inr") or 0) for t in closed),
    }


def split_name(day: str) -> str:
    """Which frozen window a date belongs to, or `unassigned`."""
    for name, (start, end) in SPLIT.items():
        if start <= day <= end:
            return name
    return "unassigned"


def sweep_spread(
    *,
    sessions: list[dict[str, Any]],
    conditions: dict[str, Any],
    risk_inr: float,
    lot_timeline: list[dict[str, Any]],
    capital_inr: float,
    spreads: tuple[float, ...] = (0.5, 1.0, 2.0, 3.0, 5.0),
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """Run the same window at several assumed spreads.

    The spread is an assumption, so the result that matters is not one number
    but whether the sign survives the plausible range. A strategy that only
    works at a half-point spread was fitted to the assumption, not to the
    market, and the sweep is what makes that visible without having to know the
    true spread in advance.
    """
    out = []
    for spread in spreads:
        run = run_backtest(
            sessions=sessions,
            conditions=conditions,
            risk_inr=risk_inr,
            lot_timeline=lot_timeline,
            capital_inr=capital_inr,
            half_spread=spread,
            **kwargs,
        )
        out.append({"half_spread": spread, **run["metrics"]})
    return out


def random_baseline(
    *,
    sessions: list[dict[str, Any]],
    count: int,
    seed: int,
    **kwargs: Any,
) -> dict[str, Any]:
    """The same trade rules on randomly chosen days, seeded for reproducibility.

    This is the control that matters. The starter gate passes ~13% of sessions,
    so a filtered sample of that size could show positive expectancy purely by
    luck; the only way to know the filter earned its keep is to compare it with
    the same rules on days it did not choose.

    `bypass_gate=True` is what makes it a control. Sampling sessions and then
    still running the gate - as the first version did - measures the gate a
    second time on a different sample and returns two trades from 25 draws,
    which says nothing about the gate and everything about the sample. Sizing,
    the entry gap check and the exit rules stay on: the question is what the
    *filter* earns, not whether risk management matters.
    """
    import random

    rng = random.Random(seed)
    chosen = sessions if count >= len(sessions) else rng.sample(sessions, count)
    run = run_backtest(sessions=chosen, bypass_gate=True, **kwargs)
    return run["metrics"]


def buy_and_hold(
    index_bars: list[dict[str, Any]],
    capital_inr: float,
    start: str | None = None,
    end: str | None = None,
) -> dict[str, Any]:
    """Index return over the same window, as the do-nothing reference.

    Deliberately reported rather than compared like-for-like: it is the same
    capital exposed to the same direction with no premium paid and no decay, so
    it bounds what a passive alternative would have returned. Comparing it to a
    net-of-charges option expectancy directly would be a category error.

    `start`/`end` are required to be honest about the window. Given the whole
    2016-2026 archive this would report a decade of index return against a
    backtest covering 2021-2024, which is not a comparison, it is a boast.
    """
    window = [
        b
        for b in index_bars
        if (start is None or _iso(b["date"]) >= start)
        and (end is None or _iso(b["date"]) <= end)
    ]
    if len(window) < 2:
        return {"net_pnl_inr": 0.0, "net_expectancy": None, "hit_rate_pct": None,
                "index_return_pct": None, "bars": len(window)}
    first = float(window[0]["close"])
    last = float(window[-1]["close"])
    net = capital_inr * (last / first - 1.0)
    return {
        "net_pnl_inr": net,
        "net_expectancy": None,
        "hit_rate_pct": None,
        "index_return_pct": 100.0 * (last / first - 1.0),
        "start": _iso(window[0]["date"]),
        "end": _iso(window[-1]["date"]),
        "bars": len(window),
    }
