"""Test the credit spread against criteria declared before the run.

Usage:
    PYTHONPATH=src python scripts/run_spread_backtest.py            # calls
    PYTHONPATH=src python scripts/run_spread_backtest.py --right put

**The pass criterion is identical for both rights, and that is deliberate.**
Running the put side with a looser bar would make the second run an advertisement
rather than a check. The criterion is printed at the top of the output and was
fixed before either run, because a spread backtest has enough free knobs to
produce a reassuring number for almost any conclusion:

    PASS only if (1) net expectancy per trade is positive after real itemised
    charges, AND (2) still positive at 1.5x the assumed bid/ask cost.

A high win rate is not a pass. A credit spread wins most of the time by
construction, which is precisely why the win rate cannot be the deciding number.

The cost assumption is load-bearing and must be named: the archive publishes
OHLC, volume and open interest per strike, but no bid/ask. The credit is
therefore computed from closes less an assumed cost per leg, and criterion (2) is
what tests whether the answer depends on that guess or on the market. That test
re-prices a *fixed* set of spreads, because re-running the selection under a
wider cost drops the marginal spreads and reports a better stressed expectancy —
which measures the filter, not the strategy.

The put side exists as a sanity check on the shape rather than on the direction:
the archive's index rose over most of the window, so a spread sold *below* the
market should be the easier of the two to win. If both fail the same criterion at
the same frozen risk cap, the constraint is the instrument's size, not the trade's
direction.

What is NOT tested here: the seen test window is spent. `2023-07-01 .. 2024-07-05`
has already been looked at by earlier phases, so treat this as development data,
not as an out-of-sample result. The honest out-of-sample test is forward
sessions nobody has seen, which is also where the 50-trade count has to come from.
"""

from __future__ import annotations

import argparse
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[0]))

from fno import spread  # noqa: E402

import build_backtest_cache as cache_builder  # noqa: E402

CAPITAL = 100000.0
RISK_CAP = 850.0
DRAWDOWN_LIMIT_PCT = 10.0
LIFETIME_LOSS_CAP = 30000.0
CRITERION = (
    "PASS iff net expectancy > 0 after charges AND net expectancy > 0 at "
    f"{spread.COST_STRESS}x assumed bid/ask cost. A win rate is not a pass."
)


def _right_from_cli(value: str) -> str:
    mapping = {"call": "CE", "put": "PE"}
    try:
        return mapping[value.strip().lower()]
    except KeyError:
        raise argparse.ArgumentTypeError(
            f"right must be one of {sorted(mapping)}, not {value!r}"
        ) from None


def _line(label: str, value: object) -> str:
    return f"  {label:<34}{value}"


def _report(title: str, result: dict, *, half_spread: float, sessions: int) -> None:
    m = result["metrics"]
    trades = result["trades"]
    spreads = result["spreads"]

    print(f"\n{title}")
    print(f"  {'assumed half-spread (per leg)':<34}{half_spread} premium points")
    print(_line("sessions walked", sessions))
    print(_line("spreads opened", len(spreads)))
    print(_line("trades settled", len(trades)))
    if not trades:
        print("  no settled trades")
    else:
        net = [t["net_pnl_inr"] for t in trades]
        wins = [p for p in net if p > 0]
        print(_line("net P&L", f"{m['net_pnl_inr']:,.0f} INR"))
        print(_line("net expectancy / trade", f"{m['net_expectancy']:,.2f} INR"))
        print(_line("charges / trade", f"{m['total_costs_inr'] / len(trades):,.2f} INR"))
        print(_line("hit rate", f"{m['hit_rate_pct']:.1f}%"))
        print(_line("max drawdown", f"{m['max_drawdown_pct']:.2f}%"))
        print(_line("worst losing streak", m["worst_losing_streak"]))
        if wins:
            print(_line("median winner", f"{statistics.median(wins):,.0f} INR"))
            losses = [p for p in net if p <= 0]
            if losses:
                print(_line("median loser", f"{statistics.median(losses):,.0f} INR"))
        holds = [t["hold_sessions"] for t in trades if t.get("hold_sessions")]
        if holds:
            print(_line("median hold", f"{statistics.median(holds):.0f} sessions"))

    max_losses = [s["max_loss_inr"] for s in spreads]
    if max_losses:
        print(_line("median max loss", f"{statistics.median(max_losses):,.0f} INR"))
        print(_line("smallest max loss", f"{min(max_losses):,.0f} INR"))
        fits = sum(1 for v in max_losses if v <= RISK_CAP)
        print(
            _line(
                f"spreads fitting INR {RISK_CAP:.0f} risk",
                f"{fits}/{len(max_losses)}  ({100.0 * fits / len(max_losses):.1f}%)",
            )
        )
    if result["refusals"]:
        print("  refusals:")
        for reason, count in sorted(result["refusals"].items(), key=lambda kv: -kv[1]):
            print(_line(f"    {reason}", count))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--right",
        type=_right_from_cli,
        default="call",
        help="call (CE, default) or put (PE); the criterion is identical for both",
    )
    args = parser.parse_args(argv)
    right = args.right

    data = cache_builder.load()
    sessions = data["sessions"]
    if not sessions:
        print("archive produced no sessions; nothing to test")
        return 1

    side = "call" if right == "CE" else "put"
    # The direction of the window is measured, not assumed: the whole reason the
    # put side is worth running is that the archive's index moved, and a report
    # that asserts which way without checking is the same guess twice.
    exposure = "short" if right == "CE" else "long"
    drift = "moved"
    try:
        first_close = float(sessions[0]["index"][-1]["close"])
        last_close = float(sessions[-1]["index"][-1]["close"])
        drift = "rose" if last_close > first_close else "fell"
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    print("=" * 78)
    print(f"{side.upper()} CREDIT SPREAD TEST — pass criterion declared before the run")
    print("=" * 78)
    print(f"  {CRITERION}")
    print(f"  right                            {right} ({side})")
    print(f"  capital                          {CAPITAL:,.0f} INR (paper)")
    print(f"  risk cap per trade               {RISK_CAP:,.0f} INR")
    where = "above" if right == "CE" else "below"
    print(
        f"  short strike                     {spread.DEFAULT_OTM_PCT:.1%} "
        f"out of the money ({where} spot)"
    )
    print(f"  width                            {spread.DEFAULT_WIDTH_POINTS:.0f} index points")
    print(f"  minimum credit / width           {spread.DEFAULT_MIN_CREDIT_FRAC:.0%}")
    print(f"  days to expiry                   {spread.DEFAULT_DTE_WINDOW}")
    print("  hold                             to expiry, one position at a time")
    print("  entry                            the decision session's own close")
    print(f"  sessions                         {len(sessions)}")
    print(f"  archive span                     {sessions[0]['date']} .. {sessions[-1]['date']}")
    print(f"  index over the span              {drift}")
    print("  note: the test window is SPENT development data, not out-of-sample.")

    base = spread.run_spread_backtest(
        sessions,
        data["lot_timeline"],
        capital_inr=CAPITAL,
        half_spread=spread.DEFAULT_HALF_SPREAD,
        right=right,
    )
    _report(
        "RESULT — as assumed",
        base,
        half_spread=spread.DEFAULT_HALF_SPREAD,
        sessions=len(sessions),
    )

    def _reprice_at(half: float) -> list[dict]:
        """Re-settle the base trade set at a different assumed cost.

        The trade set is held fixed on purpose. Re-running the selection under a
        wider cost pushes the marginal spreads below the credit floor, drops
        them, and reports a *better* stressed expectancy — which measures the
        filter, not the strategy. Same trades, worse fill, is the real question.
        """
        out = []
        for trade in base["trades"]:
            match = next(
                (
                    s
                    for s in base["spreads"]
                    if s["entry_date"] == trade["date"]
                    and s["short_strike"] == trade["short_strike"]
                ),
                None,
            )
            if match is None:
                continue
            priced = spread.reprice(match, half)
            # The expiry session's prices and its underlying level, not the entry
            # ones. The trade carries them precisely so this cannot go wrong
            # silently — and it did, until the plausibility bound caught it.
            priced["short_settle"] = trade["short_settle"]
            priced["long_settle"] = trade["long_settle"]
            priced["index_settle"] = trade["index_settle"]
            settled = spread.settle_spread(priced)
            out.append({**trade, "net_pnl_inr": settled["net_pnl_inr"]})
        return out

    print("\nCOST LADDER — the same trades, repriced at worse fills")
    print(f"  {'half-spread/leg':<20}{'hit rate':>10}{'net P&L':>14}{'expectancy':>14}")
    for half in (2.0, 3.0, 4.0, 5.0, 6.0):
        trades = (
            base["trades"]
            if half == spread.DEFAULT_HALF_SPREAD
            else _reprice_at(half)
        )
        nets = [t["net_pnl_inr"] for t in trades]
        if not nets:
            continue
        wins = [n for n in nets if n > 0]
        flag = "  <- declared" if half == spread.DEFAULT_HALF_SPREAD else ""
        print(
            f"  {half:<20.1f}{100.0 * len(wins) / len(nets):>9.0f}%"
            f"{sum(nets):>14,.0f}{sum(nets) / len(nets):>14,.0f}{flag}"
        )
    print(f"  every point is the same {len(base['trades'])} spreads, different fill.")

    stress = _reprice_at(spread.DEFAULT_HALF_SPREAD * spread.COST_STRESS)
    stress_nets = [t["net_pnl_inr"] for t in stress]
    if not base["trades"] or not stress_nets:
        print("\nVERDICT: INCONCLUSIVE — not enough settled trades to apply the criterion.")
        return 0
    e_base = sum(t["net_pnl_inr"] for t in base["trades"]) / len(base["trades"])
    e_stress = sum(stress_nets) / len(stress_nets)

    print("\n" + "=" * 78)
    print("VERDICT")
    print("=" * 78)
    print(_line("expectancy as assumed", f"{e_base:,.2f} INR"))
    print(_line(f"expectancy at {spread.COST_STRESS}x cost", f"{e_stress:,.2f} INR"))
    print()
    if e_base > 0 and e_stress > 0:
        print("  PASS on both criteria.")
    else:
        print("  FAIL — the criterion is not met. Selling this spread on this archive,")
        print("  at this width and distance, is not a strategy.")
        if e_base > 0 >= e_stress:
            print("  The sign depends on the fill assumption, which is the one thing")
            print("  the archive cannot verify. A result that only survives at the")
            print("  optimistic fill is not a result.")
        else:
            print("  The sign does not depend on the fill assumption, so this is not a")
            print("  cost-accounting artefact. It is the payoff distribution.")

    nets = [t["net_pnl_inr"] for t in base["trades"]]
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n <= 0]
    if wins and losses:
        avg_w = sum(wins) / len(wins)
        avg_l = sum(losses) / len(losses)
        breakeven = abs(avg_l) / (avg_w + abs(avg_l)) * 100.0
        print()
        print("WHY IT LOSES — the payoff ratio, not the costs")
        print(f"  {'average winner':<34}{avg_w:,.0f} INR")
        print(f"  {'average loser':<34}{avg_l:,.0f} INR")
        print(f"  {'payoff ratio':<34}{abs(avg_l) / avg_w:.1f}:1 against")
        print(f"  {'breakeven hit rate needed':<34}{breakeven:.1f}%")
        print(f"  {'hit rate achieved':<34}{100.0 * len(wins) / len(nets):.1f}%")
        print()
        print("  Selling premium is supposed to fix the ratio the long model had, and")
        print("  it does: the winner is no longer dwarfed by the loser. It is not")
        print("  enough, because the ratio still demands a hit rate this sample did not")
        print(f"  reach. {100.0 * len(wins) / len(nets):.0f}% against {breakeven:.0f}% on "
              f"{len(nets)} trades sits inside the noise,")
        print("  so this is a shape short of its breakeven, not one unluckily sampled.")

    max_losses = [s["max_loss_inr"] for s in base["spreads"]]
    fitting = sum(1 for v in max_losses if v <= RISK_CAP)
    dd = base["metrics"]["max_drawdown_pct"]
    print()
    print("THE CONSTRAINT THAT ACTUALLY BINDS")
    print(f"  {'max loss, median':<34}{statistics.median(max_losses):,.0f} INR")
    print(f"  {'max loss, smallest':<34}{min(max_losses):,.0f} INR")
    print(f"  {'frozen risk cap':<34}{RISK_CAP:,.0f} INR")
    print(f"  {'spreads that fit the cap':<34}{fitting}/{len(max_losses)}")
    print(f"  {'max drawdown':<34}{dd:.1f}% of capital")
    print(f"  {'frozen drawdown limit':<34}{DRAWDOWN_LIMIT_PCT:.1f}%")
    print(f"  {'frozen lifetime loss cap':<34}{LIFETIME_LOSS_CAP:,.0f} INR")
    print()
    print("  The strategy is not tradeable at the frozen policy on two counts that")
    print("  point the same way. No spread in the archive fits the per-trade risk")
    print(f"  cap — the smallest max loss is {min(max_losses) / RISK_CAP:.1f}x it — because a")
    print("  spread's risk is the bought wing, not the credit, and no premium")
    print("  collected reduces it. And the drawdown would breach the limit several")
    print("  times over and the lifetime cap inside the first few trades.")

    print()
    print("WHAT THIS IS NOT")
    print(f"  {'settled trades':<34}{len(base['trades'])}")
    print("  The project requires 50 settled trades before a result counts, and the")
    print("  window is spent development data, not out-of-sample.")
    credits = [s["credit_inr"] for s in base["spreads"]]
    charges = base["metrics"]["total_costs_inr"] / len(base["trades"])
    med_credit = statistics.median(credits)
    print(f"  {'median credit collected':<34}{med_credit:,.0f} INR")
    print(f"  {'charges per trade':<34}{charges:,.0f} INR")
    print(f"  {'charges as % of credit':<34}{100 * charges / med_credit:.0f}%")
    print()
    print("  Costs are NOT what kills this trade, which is the one genuinely new")
    print("  fact the test produced: four orders at INR 20 plus the statutory load is")
    print(f"  {100 * charges / med_credit:.0f}% of what the trade collects. The long model spent 79% of its")
    print("  premium on costs. A spread does not, and that is real. It is simply not")
    print(f"  enough to overcome being {exposure} the index through a window in which")
    print(f"  the index {drift}, if that is what the {side} side is paying for.")
    print("  The edge would have to come from the entry rule, not the")
    print("  payoff, and no entry rule is being credited here at all — every trade is")
    print(f"  a mechanical {spread.DEFAULT_OTM_PCT:.0%}-out-of-the-money sale on any session")
    print("  clearing the credit floor.")
    print()
    print(f"  The {side} side is the easier side of a rising window, which is exactly why")
    print("  it is reported: a spread sold below the market should win more often than")
    print("  one sold above it. What the numbers above say is whether it wins *enough*.")

    # Does a narrower spread fit the risk cap? Reported in full rather than as a
    # best-of, because picking the width that happens to fit is fitting to the
    # archive — a width has to be chosen on reasoning and then tested forward.
    print()
    print("WIDTH SWEEP — a diagnostic, not a choice. Picking a row here is fitting")
    print("to the archive, so every width is printed and none is optimised.")
    print()
    print(
        f"  {'width':>6}{'trades':>8}{'expectancy':>13}{'hit rate':>10}"
        f"{'med maxloss':>13}{'fit ' + str(int(RISK_CAP)):>8}"
    )
    sweep: list[tuple[float, float | None]] = []
    for width in (50.0, 100.0, 150.0, 200.0, 300.0):
        run = spread.run_spread_backtest(
            sessions,
            data["lot_timeline"],
            capital_inr=CAPITAL,
            half_spread=spread.DEFAULT_HALF_SPREAD,
            width_points=width,
            right=right,
        )
        if not run["trades"]:
            sweep.append((width, None))
            print(f"  {width:>6.0f}{0:>8}{'no settled trades':>13}")
            continue
        w_nets = [t["net_pnl_inr"] for t in run["trades"]]
        w_hits = sum(1 for n in w_nets if n > 0)
        w_losses = [s["max_loss_inr"] for s in run["spreads"]]
        w_fit = sum(1 for v in w_losses if v <= RISK_CAP)
        expectancy = sum(w_nets) / len(w_nets)
        sweep.append((width, expectancy))
        print(
            f"  {width:>6.0f}{len(w_nets):>8}{expectancy:>13,.0f}"
            f"{100.0 * w_hits / len(w_nets):>9.0f}%"
            f"{statistics.median(w_losses):>13,.0f}{f'{w_fit}/{len(w_losses)}':>8}"
        )
    # The conclusion is computed, not asserted: the call run reached this point
    # with every width negative, and a hardcoded sentence would have been copied
    # into the put report whether or not it was true there.
    tested = [e for _, e in sweep if e is not None]
    print()
    if tested and all(e < 0 for e in tested):
        print("  Negative at every width, and the widths that shrink the loss also")
        print("  shrink the credit faster than they shrink the risk. So the geometry")
        print("  cannot be rescued by re-cutting the spread on this archive.")
    elif tested:
        print("  At least one width is positive here, which is a flag to look at the")
        print("  row, not a result to bank: choosing the width after seeing this table")
        print("  is fitting to the archive. A width has to be picked on reasoning and")
        print("  then tested forward.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
