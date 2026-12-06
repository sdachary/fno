"""Phase 3 backtest: it must reproduce the system, not a version of it.

The tests here are mostly about refusal rather than profit. A backtest that
reimplements the indicators can agree with the system on the easy sessions and
disagree on the hard ones, and the disagreement is invisible in a summary line
of expectancy. So feature equality is pinned against `features.compute` on real
archive days, and the accounting tests are built so that flattering the result
is what breaks them.
"""

import pathlib
import sys
import unittest
from datetime import date, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

from fno import backtest  # noqa: E402
from fno.books import validate_book  # noqa: E402
from fno.features import compute  # noqa: E402

CONDITIONS = {
    "trend": "up",
    "rsi_max": 68.0,
    "rsi_min": 40.0,
    "macd_above_signal": True,
    "atr_pct_max": 0.02,
    "volume_ratio_min": 0.8,
    "dte_min": 3,
    "dte_max": 21,
    "required_features": ["trend", "rsi", "macd", "macd_signal", "atr_pct", "volume_ratio", "dte"],
    "config_version": "test-v1",
    # The visual flux readout is part of the shared session now. These are the
    # weights already declared in config/conditions.toml, not new thresholds.
    "flux": {"macd_weight": 0.2, "rsi_weight": 0.2,
             "breadth_weight": 0.2, "volume_weight": 0.3},
    "bias_thresholds": {"strong_bullish_momentum": 0.7, "bullish_momentum": 0.3,
                        "bearish_momentum": -0.3, "strong_bearish_momentum": -0.7},
}
RISK = 850.0
LOT_25 = [{"symbol": "NIFTY", "from": "2020-01-01", "lot": 25}]

# A rising synthetic index. Real bars are used for the equality test; these exist
# so the accounting tests do not each pay for an archive read.
_CACHE = None

# The archive is gitignored - 869 option-chain zips and 1,420 index files is not
# something to commit - so a fresh CI checkout has none of it. These tests read
# real bars on purpose (a synthetic ramp has RSI 100 and only exercises the
# refusal path), which means without the archive they fail rather than skip.
#
# So the archive-dependent tests are skipped explicitly when it is absent. The
# alternative, fetching it during CI, would add minutes to every push to run
# tests a local checkout already covers; the schedule job still runs the full
# suite against a fetched archive.
NEEDS_ARCHIVE = unittest.skipUnless(
    (pathlib.Path(__file__).resolve().parents[1] / "data/nse/derived/backtest_sessions.pkl").exists(),
    "archive not present (gitignored; run scripts/build_backtest_cache.py)",
)


def real_window(offset=110, length=150):
    """A real Nifty 50 window that passes the starter gate.

    Raises `unittest.SkipTest` when the archive is absent, because most classes
    in this file reach the archive through `session()` rather than calling this
    directly. Guarding here covers them all, and a test that skips loudly is
    better than one that fails on an empty directory.

    The default offset was 40 under the old (mis-aligned) MACD. After fixing the
    alignment, that window no longer passes `macd_above_signal`; 110 is the first
    real window that passes the same starter gate with correct indicators.

    Real bars, not a synthetic ramp. The first version of this file used a
    straight rising line, and it was refused by `rsi_max` on all ten sessions
    because a monotonic ramp has RSI 100 - the fixture was arguing with the
    market rather than exercising the engine. A fixture that cannot pass the
    gate it feeds tests only the refusal path.
    """
    global _CACHE
    if _CACHE is None:
        import build_backtest_cache as cache_builder

        try:
            _CACHE = cache_builder.load()
        except FileNotFoundError:
            raise unittest.SkipTest(
                "archive not present (gitignored; run scripts/build_backtest_cache.py)"
            ) from None
    bars = _CACHE["bars"][offset : offset + length]
    return [
        {k: b[k] for k in ("open", "high", "low", "close", "volume")} for b in bars
    ]


# A single call row carrying the identity columns `nifty_call_candidates` needs.
#
# The prices are synthetic but the SHAPE is the archive's, and the premium is
# chosen to be one the INR 850 cap actually affords at lot 25 (~31 after
# spread+slippage). An arbitrary round number does not survive the selector: a
# 31 premium at lot 50 was refused as max_loss_over_limit, so every test that
# expected a filled trade saw a refusal instead and the suite read as a failure
# of the engine rather than of the fixture.
CHAIN_ROW = {
    "INSTRUMENT": "OPTIDX",
    "SYMBOL": "NIFTY",
    "EXPIRY_DT": "20-Jul-2024",
    "STRIKE_PR": "150.0",
    "OPTION_TYP": "CE",
    "OPEN": "12.0",
    "HIGH": "14.0",
    "LOW": "11.5",
    "CLOSE": "13.0",
    "CONTRACTS": "5000",
    "SETTLE_PR": "13.0",
    "OPEN_INT": "10000",
    "CHG_IN_OI": "500",
}


def session(day, rows=None, next_rows=None, index=None):
    return {
        "date": day,
        "index": real_window() if index is None else index,
        "rows": [CHAIN_ROW] if rows is None else rows,
        "next_rows": [CHAIN_ROW] if next_rows is None else next_rows,
    }


def run(sessions, **kwargs):
    defaults = dict(
        conditions=CONDITIONS,
        risk_inr=RISK,
        lot_timeline=LOT_25,
        capital_inr=100000.0,
        half_spread=1.0,
        slippage=0.5,
        stop_pct=0.03,
        # A 200-rupee target, not the owner's 450. Two constraints bracket it:
        # at a 12 premium the 450 target needs 450/25 = 18 points of gain against
        # a 3% stop 0.4 points away, so it is unreachable by construction; and
        # below ~150 the selector's net floor refuses every contract outright.
        # 200 is the reachable band these exit tests actually exercise. The
        # unreachable-owner-target finding is pinned separately in
        # TestTargetReachability.
        target_inr=200.0,
        min_volume=1000,
    )
    defaults.update(kwargs)
    return backtest.run_backtest(sessions=sessions, **defaults)


@NEEDS_ARCHIVE
class TestFeatureParity(unittest.TestCase):
    """The plan's hard prerequisite: the backtest does not reimplement features."""

    def test_backtest_uses_features_compute_not_its_own_maths(self):
        """Replacing `features.compute` with a stub must change the backtest.

        A backtest with its own indicator copy is indistinguishable from this one
        until it disagrees, and it will disagree on the sessions that decide the
        result. Patching the module the engine calls is the only assertion that
        catches the copy being introduced later.
        """
        calls = []
        original = backtest.features.compute

        def spy(bars, **kwargs):
            calls.append((len(bars), kwargs.get("day")))
            return original(bars, **kwargs)

        backtest.features.compute = spy
        try:
            run([session(__import__("datetime").date(2024, 7, 1))])
        finally:
            backtest.features.compute = original
        self.assertEqual(len(calls), 1, "backtest did not call features.compute")

    def test_backtest_calls_gates_rather_than_reimplementing_them(self):
        """Same argument for the gate: it must be `gates.evaluate_or_raise`."""
        calls = []
        original = backtest.gates.evaluate_or_raise

        def spy(features_dict, conditions):
            calls.append(conditions["config_version"])
            return original(features_dict, conditions)

        backtest.gates.evaluate_or_raise = spy
        try:
            run([session(__import__("datetime").date(2024, 7, 1))])
        finally:
            backtest.gates.evaluate_or_raise = original
        self.assertEqual(calls, ["test-v1"])

    def test_features_on_real_archive_days_match_compute(self):
        """Same session, computed both ways, on real bars.

        The bars come from the shared cache rather than a second reader written
        here. The original version re-implemented the index loader inline, read
        three yearly files and found 3 sessions — not because the archive is
        sparse but because the files are named by download date and heavily
        overlap, so a short prefix is nearly all duplicates.
        """
        bars = real_window()

        from_engine = {}
        original = backtest.features.compute

        def capture(bars_in, **kwargs):
            result = original(bars_in, **kwargs)
            from_engine.update(result)
            return result

        backtest.features.compute = capture
        try:
            run([session(date(2024, 7, 1), index=bars)])
        finally:
            backtest.features.compute = original
        direct = compute(bars)
        for name in ("rsi", "macd", "macd_signal", "atr_pct", "volume_ratio", "trend"):
            self.assertEqual(
                from_engine[name], direct[name], f"{name} diverges from features.compute"
            )


class TestNoLookahead(unittest.TestCase):
    """Exit prices are derived, not guessed.

    At a 13 close, lot 25, half-spread 1 and slippage 0.5 the entry fill is
    14.5, so a 3% stop sits at 14.06 and the 200-rupee target at 22.5. The
    first version of this class carried prices from an older 31-premium fixture,
    so every scenario either tripped the risk cap or hit the stop for a reason
    that had nothing to do with the behaviour under test.
    """

    DAY = date(2024, 7, 1)

    def test_entry_uses_the_next_session_open_not_the_signal_close(self):
        """The signal is made at T's close, so T's close cannot be the fill.

        Filling at the signal day's close is the single most flattering bug a
        daily backtest can have: it books the exact price the signal was
        computed from, which no order could have captured.
        """
        next_row = dict(CHAIN_ROW, OPEN="12.5", HIGH="14.0", LOW="12.0", CLOSE="13.5")
        result = run([session(self.DAY, next_rows=[next_row])])
        taken = [t for t in result["trades"] if t["action"] == "TAKE"]
        self.assertTrue(taken, "a real gate-passing window with an affordable chain must trade")
        self.assertEqual(taken[0]["entry_open"], 12.5)
        # The fill comes from the NEXT session's open, not the signal close:
        # 12.5 + 1.0 half-spread ask + 0.5 slippage = 14.0 at lot 25. Booking
        # 13.0 here would be the signal-day close, the fill no order could get.
        self.assertAlmostEqual(taken[0]["entry_fill"], 14.0)
        self.assertAlmostEqual(taken[0]["cost_inr"], 14.0 * 25)

    def test_oversized_gap_at_entry_is_refused_rather_than_booked(self):
        """A gap past the risk limit is a no-trade, not a smaller-than-planned loss.

        The contract was sized on day T's close. Letting a gap through books the
        backtest's worst losses exactly where the size rule was meant to act.
        """
        # 90 x 25 = 2250 of premium against an 850 limit: unaffordable on arrival.
        gapped = dict(CHAIN_ROW, OPEN="90.0", HIGH="95.0", LOW="88.0", CLOSE="92.0")
        result = run([session(self.DAY, next_rows=[gapped])])
        row = result["trades"][0]
        self.assertEqual(row["action"], "NONE")
        self.assertEqual(row["no_trade_reason"], "entry_over_risk")
        self.assertEqual(result["metrics"]["closed_trades"], 0)

    def test_stop_wins_when_the_day_range_contains_both_it_and_the_target(self):
        """Daily bars cannot order the two, so the pessimistic order is assumed."""
        both = dict(CHAIN_ROW, OPEN="12.5", HIGH="99.0", LOW="9.0", CLOSE="50.0")
        result = run([session(self.DAY, next_rows=[both])])
        taken = [t for t in result["trades"] if t["action"] == "TAKE"]
        self.assertTrue(taken)
        self.assertEqual(taken[0]["exit_reason"], "stop")
        self.assertLess(taken[0]["net_pnl_inr"], 0.0)

    def test_target_wins_when_only_the_target_is_reached(self):
        # High 23.0 clears the 22.5 target; low 14.2 stays above the 14.06 stop.
        above = dict(CHAIN_ROW, OPEN="12.5", HIGH="23.0", LOW="14.2", CLOSE="21.0")
        result = run([session(self.DAY, next_rows=[above])])
        taken = [t for t in result["trades"] if t["action"] == "TAKE"]
        self.assertEqual(taken[0]["exit_reason"], "target")
        self.assertGreater(taken[0]["net_pnl_inr"], 0.0)

    def test_daily_hold_closes_out_when_neither_level_is_touched(self):
        neither = dict(CHAIN_ROW, OPEN="12.5", HIGH="18.0", LOW="14.2", CLOSE="16.0")
        result = run([session(self.DAY, next_rows=[neither])])
        taken = [t for t in result["trades"] if t["action"] == "TAKE"]
        self.assertEqual(taken[0]["exit_reason"], "hold_close")


class TestMultiDayHold(unittest.TestCase):
    """The 'hold longer' experiment: a position spanning more than one session.

    `book()` builds sessions whose `next_rows` is the following session's `rows`,
    the way `build_backtest_cache` assembles them. The older `session()` helper
    lets the two diverge, and a hold reads `rows` directly — so a fixture that
    set only `next_rows` was describing a market where the contract's own bar
    disagreed with what the previous day claimed it would be, and the engine
    correctly exited on a stop that fixture had never intended.
    """

    DAY = date(2024, 7, 1)
    # Measured, not guessed. The selector sizes at lot 25 and the entry fills at
    # open + half-spread + slippage, so an entry on a 15.0 open lands at 16.5 and
    # the levels are 16.5 * 0.97 = 16.005 and 16.5 + 200/25 = 24.5. The first
    # version of these fixtures assumed a 12.5 entry, which put the stop at
    # 12.125 and made every "quiet" bar a stop — the engine was right and the
    # fixture was describing a different trade.
    QUIET = dict(CHAIN_ROW, OPEN="15.0", HIGH="19.0", LOW="16.5", CLOSE="18.0")
    TARGET = dict(CHAIN_ROW, OPEN="18.0", HIGH="26.0", LOW="18.0", CLOSE="25.0")
    STOP = dict(CHAIN_ROW, OPEN="18.0", HIGH="19.0", LOW="14.0", CLOSE="15.0")
    BOTH = dict(CHAIN_ROW, OPEN="15.0", HIGH="99.0", LOW="9.0", CLOSE="50.0")

    def book(self, *bars, first=date(2024, 7, 1)):
        """`bars[0]` is the signal day; entry is at `bars[1]`'s open."""
        days = [first + timedelta(days=i) for i in range(len(bars))]
        return [
            {
                "date": days[i],
                "index": real_window(),
                "rows": [b],
                "next_rows": [bars[i + 1]] if i + 1 < len(bars) else [b],
            }
            for i, b in enumerate(bars)
        ]

    def first_take(self, result):
        takes = [t for t in result["trades"] if t["suggestion"] == "TAKE"]
        self.assertTrue(takes, "no trade was taken; the fixture failed the gate")
        return takes[0]

    def test_a_position_survives_a_session_that_touches_neither_level(self):
        """The whole experiment: a quiet bar does not end the hold.

        If this closed on the first bar the hold never happened, and a green
        suite would be reporting that "hold longer" is byte-identical to "hold
        one day" — the one result that would make the comparison meaningless.
        """
        result = run(
            self.book(CHAIN_ROW, self.QUIET, self.QUIET), max_hold_sessions=2
        )
        taken = self.first_take(result)
        self.assertEqual(taken["exit_reason"], "horizon_close")
        self.assertEqual(taken["hold_sessions"], 2)
        self.assertIsNotNone(taken["net_pnl_inr"])

    def test_a_target_on_a_later_session_is_kept_rather_than_left_on_the_table(self):
        """The mechanism that could make holding longer pay.

        The entry session is quiet; the session after it reaches the target. Under
        the daily hold the position was already closed before the target existed.
        """
        result = run(
            self.book(CHAIN_ROW, self.QUIET, self.TARGET), max_hold_sessions=2
        )
        taken = self.first_take(result)
        self.assertEqual(taken["exit_reason"], "target")
        self.assertGreater(taken["net_pnl_inr"], 0.0)

    def test_the_same_book_closes_at_the_quiet_close_under_the_daily_hold(self):
        """The comparison the experiment rests on, on identical data.

        Same sessions, same entry, same levels — only the horizon differs. This
        is the whole claim: the longer hold keeps an exit open that the daily
        one gives up. If the two agreed, holding longer would have changed
        nothing and the Phase 3 rejection would stand unchanged.
        """
        sessions = self.book(CHAIN_ROW, self.QUIET, self.TARGET)
        daily = self.first_take(run(sessions))
        held = self.first_take(run(sessions, max_hold_sessions=2))
        self.assertEqual(daily["exit_reason"], "hold_close")
        self.assertEqual(held["exit_reason"], "target")
        self.assertGreater(held["net_pnl_inr"], daily["net_pnl_inr"])

    def test_a_stop_on_a_later_session_still_stops_the_position(self):
        """Holding longer must not mean tolerating a loss to reach the target."""
        result = run(
            self.book(CHAIN_ROW, self.QUIET, self.STOP), max_hold_sessions=2
        )
        taken = self.first_take(result)
        self.assertEqual(taken["exit_reason"], "stop")
        self.assertLess(taken["net_pnl_inr"], 0.0)

    def test_stop_wins_over_target_on_a_later_session_too(self):
        """The pessimistic order has to survive being wrapped in a loop."""
        result = run(self.book(CHAIN_ROW, self.BOTH), max_hold_sessions=4)
        taken = self.first_take(result)
        self.assertEqual(taken["exit_reason"], "stop")
        self.assertLess(taken["net_pnl_inr"], 0.0)

    def test_the_hold_blocks_a_second_entry_and_is_booked_as_held(self):
        """One position at a time, and the held days stay in the book.

        The risk budget is sized per trade, so a second entry taken while the
        first is open risks twice the limit the policy authorises. And the held
        days must be rows: a book missing them divides by a shorter trading year
        than the one it traded, overstating selectivity.
        """
        result = run(
            self.book(CHAIN_ROW, self.QUIET, self.QUIET, self.QUIET),
            max_hold_sessions=3,
        )
        takes = [t for t in result["trades"] if t["suggestion"] == "TAKE"]
        self.assertEqual(len(takes), 1)
        holds = [t for t in result["trades"] if t["action"] == "HOLD"]
        self.assertEqual(len(holds), 3)
        for row in holds:
            # A day in the market is not a day the gate refused.
            self.assertIsNone(row.get("no_trade_reason"))
        self.assertEqual(result["metrics"]["trading_days"], 4)

    def test_a_held_session_is_excluded_from_the_refusal_counts(self):
        """`refusals` counts gate decisions. A hold is not one."""
        result = run(
            self.book(CHAIN_ROW, self.QUIET, self.QUIET, self.QUIET),
            max_hold_sessions=3,
        )
        self.assertEqual(sum(result["refusals"].values()), 0)

    def test_an_open_position_at_the_end_of_the_archive_books_no_pnl(self):
        """Running out of data is not a result.

        The archive ends while the hold is still open. Booking the last observed
        price as an exit would invent a close the market never made, and would
        make the final trade's expectancy depend on where the archive stops.
        """
        result = run(self.book(CHAIN_ROW, self.QUIET), max_hold_sessions=6)
        open_rows = [
            t
            for t in result["trades"]
            if t["suggestion"] == "TAKE" and t["exit_reason"] == "open"
        ]
        self.assertEqual(len(open_rows), 1)
        self.assertIsNone(open_rows[0]["net_pnl_inr"])
        self.assertEqual(result["metrics"]["closed_trades"], 0)
        self.assertIsNone(result["metrics"]["net_expectancy"])

    def test_the_hold_cannot_outlive_the_contract(self):
        """A hold stops at expiry even when a later bar would have paid.

        `CHAIN_ROW` expires 20-Jul-2024. The signal is 17-Jul so DTE is 3 and
        the gate admits it — a signal on 19-Jul would be refused by `dte_min`, and
        the first version of this test started there, so it failed on the gate
        rather than on anything about the hold. The bar after the expiry clears
        the target, which is precisely the mistake being pinned: an option that
        has expired cannot be sold into a rally, and a walk without an expiry cap
        would book that target as though it had.
        """
        result = run(
            self.book(*[CHAIN_ROW] + [self.QUIET] * 3 + [self.TARGET], first=date(2024, 7, 17)),
            max_hold_sessions=4,
        )
        taken = self.first_take(result)
        self.assertEqual(taken["exit_reason"], "expiry_close")
        self.assertIsNotNone(taken["net_pnl_inr"])
        self.assertLess(taken["exit_premium"], 24.5)

    def test_a_longer_horizon_is_not_safely_better(self):
        """The asymmetry, stated as a test so nobody assumes the opposite.

        More sessions on the clock means more bars on which the stop is live, so
        a longer hold can lose more than a shorter one on identical data. That is
        the actual cost of "hold longer" and it is why the horizon is a swept
        parameter rather than "as long as possible".
        """
        sessions = self.book(
            CHAIN_ROW, self.QUIET, self.QUIET, self.STOP, self.QUIET
        )
        short = self.first_take(run(sessions, max_hold_sessions=2))
        long = self.first_take(run(sessions, max_hold_sessions=4))
        self.assertEqual(short["exit_reason"], "horizon_close")
        self.assertEqual(long["exit_reason"], "stop")
        self.assertLess(long["net_pnl_inr"], short["net_pnl_inr"])

    def test_a_one_session_hold_settles_identically_to_the_daily_engine(self):
        """`max_hold_sessions=1` must reproduce the rejected Phase 3 baseline.

        Without this the walk could drift from `_exit_for` and every "holding
        longer helps" claim would be measured against a baseline nobody re-ran.
        The two call the same event by different names — `hold_close` and
        `horizon_close` are both "neither level was reached, take the close" — so
        the assertion is on the settled numbers, which are what the comparison
        actually rests on.
        """
        sessions = self.book(CHAIN_ROW, self.QUIET, self.TARGET)
        daily = self.first_take(run(sessions))
        one = self.first_take(run(sessions, max_hold_sessions=1))
        self.assertEqual(one["exit_premium"], daily["exit_premium"])
        self.assertEqual(one["net_pnl_inr"], daily["net_pnl_inr"])
        self.assertEqual(one["charges_inr"], daily["charges_inr"])


class TestCosts(unittest.TestCase):
    def test_every_taken_trade_pays_charges(self):
        result = run([session(date(2024, 7, 1))])
        taken = [t for t in result["trades"] if t["action"] == "TAKE"]
        self.assertTrue(taken)
        self.assertGreater(taken[0]["charges_inr"], 0.0)
        self.assertLess(taken[0]["net_pnl_inr"], taken[0]["cost_inr"])

    def test_wider_spread_lowers_expectancy_never_raises_it(self):
        """A cost the backtest assumes cannot flatter it."""
        sessions = [session(date(2024, 7, 1)) for _ in range(20)]
        narrow = run(sessions, half_spread=0.5)["metrics"]["net_pnl_inr"]
        wide = run(sessions, half_spread=5.0)["metrics"]["net_pnl_inr"]
        self.assertLessEqual(wide, narrow)

    def test_cost_free_fills_are_not_reachable(self):
        """`half_spread` is required. There is no default that books free fills."""
        with self.assertRaises(TypeError):
            backtest.run_backtest(
                sessions=[session(date(2024, 7, 1))],
                conditions=CONDITIONS,
                risk_inr=RISK,
                lot_timeline=LOT_25,
                capital_inr=100000.0,
                slippage=0.5,
                stop_pct=0.03,
            )


class TestBook(unittest.TestCase):
    def test_every_session_produces_a_valid_book_row(self):
        """Including the no-trade days.

        `books.system_metrics` counts trading days as the distinct dates in the
        book, so a book holding only its taken trades reports a selective sample
        as if it were the whole window.
        """
        from datetime import date, timedelta

        sessions = [session(date(2024, 7, 1) + timedelta(days=i)) for i in range(5)]
        result = run(sessions)
        self.assertEqual(len(result["trades"]), 5)
        ok, reasons = validate_book(result["trades"])
        self.assertTrue(ok, reasons)

    def test_every_trade_carries_the_config_version(self):
        """`evaluate_config_segmentation` cannot segment a book with no versions."""
        result = run([session(date(2024, 7, 1))])
        for trade in result["trades"]:
            self.assertEqual(trade["config_version"], "test-v1")

    def test_a_gate_refusal_is_recorded_with_its_reason(self):
        falling = [
            {"open": 200 - i, "high": 201 - i, "low": 199 - i, "close": 200 - i, "volume": 1000}
            for i in range(60)
        ]
        result = run([session(date(2024, 7, 1), index=falling)])
        self.assertEqual(result["trades"][0]["action"], "NONE")
        self.assertIn("no_trade_reason", result["trades"][0])


class TestSpreadSweep(unittest.TestCase):
    def test_sweep_reports_the_result_across_the_assumption(self):
        sweep = backtest.sweep_spread(
            sessions=[session(date(2024, 7, 1)) for _ in range(10)],
            conditions=CONDITIONS,
            risk_inr=RISK,
            lot_timeline=LOT_25,
            capital_inr=100000.0,
            slippage=0.5,
            stop_pct=0.03,
            spreads=(0.5, 1.0, 2.0),
        )
        self.assertEqual([s["half_spread"] for s in sweep], [0.5, 1.0, 2.0])
        pnls = [s["net_pnl_inr"] for s in sweep]
        self.assertEqual(pnls, sorted(pnls, reverse=True))

    def test_winner_is_reported_not_the_mean(self):
        """The field name has to say which, or a reader assumes it is net."""
        sweep = backtest.sweep_spread(
            sessions=[session(date(2024, 7, 1)) for _ in range(10)],
            conditions=CONDITIONS,
            risk_inr=RISK,
            lot_timeline=LOT_25,
            capital_inr=100000.0,
            slippage=0.5,
            stop_pct=0.03,
            spreads=(0.5, 2.0),
        )
        for row in sweep:
            self.assertIn("net_pnl_inr", row)


@NEEDS_ARCHIVE
class TestSplit(unittest.TestCase):
    def test_windows_are_contiguous_and_cover_the_archive(self):
        # 2021-01-01, not 2021-01-04: that is the first shared FO/index session
        # in the archive. The old start date bucketed real sessions as
        # `unassigned`, which is data silently dropped from every window.
        self.assertEqual(backtest.split_name("2021-01-01"), "train")
        self.assertEqual(backtest.split_name("2021-01-04"), "train")
        self.assertEqual(backtest.split_name("2022-06-30"), "train")
        self.assertEqual(backtest.split_name("2022-07-01"), "validation")
        self.assertEqual(backtest.split_name("2023-07-01"), "test")
        self.assertEqual(backtest.split_name("2024-07-05"), "test")
        self.assertEqual(backtest.split_name("2024-07-06"), "unassigned")

    def test_no_shared_archive_session_is_unassigned(self):
        """A session outside every window is a hole in the report, not a rounding error."""
        import build_backtest_cache as cache_builder

        first = cache_builder.load()["sessions"][0]["date"].isoformat()
        last = cache_builder.load()["sessions"][-1]["date"].isoformat()
        self.assertEqual(backtest.split_name(first), "train")
        self.assertEqual(backtest.split_name(last), "test")

    def test_windows_do_not_overlap(self):
        order = sorted(backtest.SPLIT.values(), key=lambda v: v[0])
        for (_, end), (start, _) in zip(order, order[1:]):
            self.assertLess(end, start)


class TestDteWindow(unittest.TestCase):
    """A 0-DTE expiry must not disqualify a chain that also holds a valid one."""

    @staticmethod
    def _chain(expiries, day=date(2024, 7, 1)):
        return [
            dict(CHAIN_ROW, EXPIRY_DT=e) for e in expiries
        ], day

    def test_a_zero_dte_expiry_does_not_refuse_the_session(self):
        """The reported DTE must come from inside the configured window.

        Taking the absolute minimum expiry lets a same-day contract drag the
        feature under `dte_min` and refuse a session that holds a perfectly good
        3-21 DTE option. On the archive this was 66 sessions refused by the very
        filter meant to select them.
        """
        rows, day = self._chain(["01-Jul-2024", "20-Jul-2024"])
        chain = backtest.nifty_call_candidates(rows, day)
        dtes = sorted(c["dte"] for c in chain)
        self.assertEqual(dtes[0], 0)
        window = backtest._expiry_window(CONDITIONS)
        in_window = [c["dte"] for c in chain if backtest._within(c["dte"], window)]
        self.assertEqual(min(in_window), 19)

    def test_a_chain_with_only_out_of_window_expiries_is_named_not_missing(self):
        far = dict(CHAIN_ROW, EXPIRY_DT="01-Dec-2024")
        result = run([session(date(2024, 7, 1), rows=[far], next_rows=[far])])
        self.assertEqual(result["trades"][0]["no_trade_reason"], "no_expiry_in_window")
        self.assertNotEqual(result["trades"][0]["no_trade_reason"], "missing_data")
        self.assertEqual(result["refusals"].get("no_expiry_in_window"), 1)


@NEEDS_ARCHIVE
class TestControls(unittest.TestCase):
    def test_random_entry_control_actually_trades(self):
        """A control that gets refused by the gate it is meant to replace measures nothing."""
        import build_backtest_cache as cache_builder

        sessions = cache_builder.load()["sessions"]
        m = backtest.random_baseline(
            sessions=sessions,
            count=40,
            seed=3,
            conditions=CONDITIONS,
            risk_inr=RISK,
            lot_timeline=LOT_25,
            capital_inr=100000.0,
            slippage=0.5,
            stop_pct=0.03,
            target_inr=200.0,
            half_spread=1.0,
        )
        # 40 random draws across a ~13% gate pass rate: re-running the gate would
        # yield roughly 5 trades. Bypassing it yields ~25, the remainder being
        # refused by the entry-price risk check, which a real book keeps. The
        # assertion is set below the theoretical maximum on purpose - what makes
        # this a control is the gap from ~5, not that every draw becomes a trade.
        self.assertGreater(m["closed_trades"], 20)

    def test_random_entry_is_reproducible_from_its_seed(self):
        sessions = [session(date(2024, 7, 1)) for _ in range(30)]
        kwargs = dict(
            conditions=CONDITIONS, risk_inr=RISK, lot_timeline=LOT_25,
            capital_inr=100000.0, slippage=0.5, stop_pct=0.03,
            target_inr=200.0, half_spread=1.0,
        )
        a = backtest.random_baseline(sessions=sessions, count=10, seed=11, **kwargs)
        b = backtest.random_baseline(sessions=sessions, count=10, seed=11, **kwargs)
        backtest.random_baseline(sessions=sessions, count=10, seed=12, **kwargs)
        self.assertEqual(a["net_pnl_inr"], b["net_pnl_inr"])
        self.assertIsNotNone(a["net_pnl_inr"])

    def test_buy_and_hold_respects_the_window_it_is_given(self):
        """A decade of index return next to a three-year backtest is not a comparison."""
        bars = [
            {"date": d, "open": 100.0, "high": 100.0, "low": 100.0, "close": c, "volume": 1.0}
            for d, c in (
                ("2020-01-01", 100.0), ("2021-01-01", 200.0),
                ("2022-01-01", 300.0), ("2023-01-01", 400.0),
            )
        ]
        whole = backtest.buy_and_hold(bars, 100000.0)
        self.assertAlmostEqual(whole["index_return_pct"], 300.0)
        windowed = backtest.buy_and_hold(bars, 100000.0, start="2021-01-01", end="2022-12-31")
        self.assertAlmostEqual(windowed["index_return_pct"], 50.0)
        self.assertEqual(windowed["start"], "2021-01-01")
        self.assertEqual(windowed["end"], "2022-01-01")

    def test_buy_and_hold_reports_nothing_rather_than_guessing_on_a_short_window(self):
        bars = [{"date": "2021-01-01", "close": 100.0}]
        self.assertIsNone(backtest.buy_and_hold(bars, 100000.0)["index_return_pct"])


class TestRefusalUnits(unittest.TestCase):
    def test_gate_days_and_contract_candidates_are_counted_separately(self):
        """One flat refusal dict produced 797 'sessions' against 865 real days.

        A gate refuses a session; the selector rejects candidates, of which a
        session holds hundreds. Summing both units made the archive look
        over-refused by arithmetic that could not be true.
        """
        sessions = [session(date(2024, 7, 1)) for _ in range(4)]
        result = run(sessions)
        gate_days = sum(v for k, v in result["refusals"].items() if not k.startswith("contract_"))
        self.assertLessEqual(gate_days, len(sessions))
        self.assertEqual(set(result["refusals"]) & set(result["refusal_candidates"]), set())


class TestMetrics(unittest.TestCase):
    def test_drawdown_and_streak_are_measured_on_the_trades(self):
        trades = [
            {"date": f"2024-01-{i:02d}", "action": "TAKE", "net_pnl_inr": pnl}
            for i, pnl in enumerate([100.0, -200.0, -200.0, 300.0, -50.0])
        ]
        m = backtest.metrics(trades, 100000.0)
        self.assertEqual(m["closed_trades"], 5)
        self.assertEqual(m["worst_losing_streak"], 2)
        self.assertAlmostEqual(m["net_pnl_inr"], -50.0)
        self.assertGreater(m["max_drawdown_pct"], 0.0)
        self.assertAlmostEqual(m["hit_rate_pct"], 40.0)

    def test_an_empty_book_reports_none_rather_than_zero(self):
        m = backtest.metrics([], 100000.0)
        self.assertIsNone(m["net_expectancy"])
        self.assertIsNone(m["hit_rate_pct"])
        self.assertEqual(m["closed_trades"], 0)

    def test_win_rate_is_not_expectancy(self):
        """A high hit rate with a few large losses is not a passing book."""
        trades = [
            {"date": f"2024-01-{i:02d}", "action": "TAKE", "net_pnl_inr": pnl}
            for i, pnl in enumerate([50.0] * 8 + [-400.0])
        ]
        m = backtest.metrics(trades, 100000.0)
        # 8 of 9, not 80%: the expectation of 80% came from counting the eight
        # winners against a round ten. The point of the test is that hit rate
        # and expectancy are different numbers, so both are pinned exactly.
        self.assertAlmostEqual(m["hit_rate_pct"], 800 / 9)
        self.assertEqual(m["net_pnl_inr"], 0.0)
        self.assertEqual(m["worst_losing_streak"], 1)


class TestContractSelection(unittest.TestCase):
    def test_backtest_uses_select_contract_not_its_own_picker(self):
        """Same prerequisite again, for the third time."""
        calls = []
        original = backtest.select_contract

        def spy(candidates, **kwargs):
            calls.append(kwargs["risk_inr"])
            return original(candidates, **kwargs)

        backtest.select_contract = spy
        try:
                run([session(date(2024, 7, 1))])
        finally:
            backtest.select_contract = original
        self.assertEqual(calls, [RISK])

    def test_illiquid_chain_is_refused_rather_than_picked(self):
        thin = dict(CHAIN_ROW, CONTRACTS="5")
        result = run([session(date(2024, 7, 1), rows=[thin])], min_volume=1000)
        self.assertEqual(result["trades"][0]["action"], "NONE")
        self.assertEqual(result["trades"][0]["no_trade_reason"], "no_viable_contract")

    def test_no_contract_for_the_next_session_is_a_no_trade(self):
        """A contract that cannot be entered next session was never a trade."""
        result = run([session(date(2024, 7, 1), next_rows=[dict(CHAIN_ROW, STRIKE_PR="999.0")])])
        self.assertEqual(result["trades"][0]["no_trade_reason"], "no_next_session")


class TestNormalisation(unittest.TestCase):
    def test_fo_rows_are_normalised_to_the_keys_the_features_read(self):
        """Without this, PCR and OI return None and fail closed silently."""
        rows = backtest.fo_feature_rows([CHAIN_ROW])
        self.assertEqual(rows[0]["right"], "CE")
        self.assertEqual(rows[0]["open_int"], 10000.0)
        self.assertEqual(rows[0]["chg_in_oi"], 500.0)

    def test_puts_are_kept_and_futures_dropped(self):
        put = dict(CHAIN_ROW, OPTION_TYP="PE")
        # "FUT" is not the bhavcopy marker for a future row. Archive futures
        # carry OPTION_TYP "XX", so filtering on INSTRUMENT would keep them and
        # the purity rule would not hold on real data.
        future = dict(CHAIN_ROW, OPTION_TYP="XX")
        rows = backtest.fo_feature_rows([CHAIN_ROW, put, future])
        self.assertEqual([r["right"] for r in rows], ["CE", "PE"])

    def test_garbage_rows_are_skipped_not_fatal(self):
        rows = backtest.fo_feature_rows([dict(CHAIN_ROW, OPEN_INT=""), {"OPTION_TYP": "XX"}])
        self.assertEqual(rows[0]["open_int"], 0.0)
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
