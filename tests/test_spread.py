"""Tests for the credit-spread shape.

The suite is small and aimed at the places where this could be quietly wrong
rather than loudly broken: the chain filters, the credit arithmetic, the expiry
settlement, and the charge direction on a short leg. A spread that reports a
plausible expectancy while mispricing its own costs is worse than one that
refuses to run.
"""

from __future__ import annotations

import unittest
from datetime import date

from fno import ledger, spread


def _ce(strike, close, *, expiry="25-Apr-2024", volume=500, settle=None, oi=1000,
        instrument="OPTIDX", option_type="CE", symbol="NIFTY", open_=None):
    """One bhavcopy row, with the fields `nifty_chain` reads."""
    return {
        "INSTRUMENT": instrument,
        "SYMBOL": symbol,
        "EXPIRY_DT": expiry,
        "STRIKE_PR": str(strike),
        "OPTION_TYP": option_type,
        "OPEN": str(open_ if open_ is not None else close),
        "HIGH": str(close),
        "LOW": str(close),
        "CLOSE": str(close),
        "SETTLE_PR": str(settle if settle is not None else close),
        "CONTRACTS": str(volume),
        "OPEN_INT": str(oi),
        "CHG_IN_OI": "0",
    }


def _chain(strikes, right="CE", **kw):
    """A flat chain at one expiry, 50-point spacing."""
    kw.setdefault("option_type", right)
    rows = [_ce(k, price, **kw) for k, price in strikes.items()]
    return spread.nifty_chain(rows, date(2024, 4, 16), right)


class TestChainFilters(unittest.TestCase):
    def test_futures_rows_are_excluded_by_instrument_not_by_accident(self):
        """A NIFTY futures row has STRIKE_PR 0 and must never become a leg.

        Every bhavcopy carries three of them. They happen to also carry
        OPTION_TYP 'XX', so an option-type filter alone would exclude them too —
        which is exactly why the intent has to be pinned by a test rather than
        left to coincidence.
        """
        fut = _ce(0, 22200, instrument="FUTIDX", option_type="XX", volume=157026)
        chain = spread.nifty_chain([fut], date(2024, 4, 16))
        self.assertEqual(chain, {})

        # And with the futures row carrying a CE type, INSTRUMENT still excludes it.
        sneaky = _ce(0, 22200, instrument="FUTIDX", option_type="CE", volume=157026)
        self.assertEqual(spread.nifty_chain([sneaky], date(2024, 4, 16)), {})

    def test_zero_volume_rows_are_dropped(self):
        """Long-dated strikes carry a stale close with no trades and near-zero OI.

        Treating one as a real quote hands out free options, which would make
        every credit look enormous.
        """
        chain = _chain({22000: 50.0, 22100: 40.0, 22400: 30.0})
        # Same row again, but nobody traded it.
        chain["2024-04-25"][22400]["volume"] = 0
        self.assertEqual(sorted(chain["2024-04-25"]), [22000, 22100, 22400])

        dropped = spread.nifty_chain(
            [_ce(22000, 50.0, volume=0), _ce(22100, 40.0)], date(2024, 4, 16)
        )
        self.assertEqual(sorted(dropped["2024-04-25"]), [22100])

    def test_other_symbols_and_rights_are_excluded(self):
        rows = [
            _ce(22000, 50.0, symbol="BANKNIFTY"),
            _ce(22000, 50.0, option_type="PE"),
        ]
        self.assertEqual(spread.nifty_chain(rows, date(2024, 4, 16)), {})

    def test_settle_pr_is_the_underlying_not_the_option(self):
        """SETTLE_PR is the index, stamped on every option row.

        Verified on 14-Jan-2021, where all 98 expiring NIFTY calls carry
        SETTLE_PR = 14595.6 while their closes run 591.85 down to 0.05. Reading
        it as a premium made every spread's expiry value zero, so every trade
        booked as a full-credit winner and STT was charged on a ~INR 14,600
        premium — a confident +INR 745 expectancy from a losing shape.
        """
        rows = [
            _ce(22000, 50.0, settle=22000.0),
            _ce(22600, 30.0, settle=22000.0),
        ]
        legs = spread.nifty_chain(rows, date(2024, 4, 16))["2024-04-25"]
        for leg in legs.values():
            self.assertEqual(leg["settle"], leg["close"])
            self.assertEqual(leg["settle_source"], "close")
            self.assertEqual(leg["index_settle"], 22000.0)

    def test_a_leg_worth_more_than_the_index_is_refused(self):
        """The bound that turns the SETTLE_PR mistake into an exception.

        A call is a claim on the index and cannot exceed it. Without this check
        the bad column books winners; with it, the trade is refused and counted.
        """
        picked = spread.select_credit_spread(
            _chain({22600: 80.0, 22900: 20.0})["2024-04-25"], 22000.0, lot=75
        )
        picked["index_settle"] = 22000.0
        # Both legs stamped with the index level, which is what SETTLE_PR holds.
        # A spread is capped by the index, so this cannot be a premium.
        picked["short_settle"] = 22000.0
        picked["long_settle"] = 22000.0
        with self.assertRaises(spread.ImplausibleSettlement):
            spread.settle_spread(picked)

    def test_a_deep_itm_call_at_intrinsic_is_accepted(self):
        """The real 14-Jan-2021 case: K=14300 settled 291.4 on an index of 14595.6.

        Intrinsic is 295.6 and the last trade was 291.4, so this must settle
        cleanly. It is the case a bound that is too tight would reject, which
        would be as damaging as the fault being guarded against.
        """
        picked = spread.select_credit_spread(
            _chain({14300: 291.4, 14600: 2.3})["2024-04-25"], 14200.0, lot=75,
            otm_pct=0.0, width_points=300.0,
        )
        picked["index_settle"] = 14595.6
        picked["short_settle"] = 291.4
        picked["long_settle"] = 2.3
        r = spread.settle_spread(picked)
        self.assertAlmostEqual(r["expiry_value_points"], 289.1)


class TestExpiryChoice(unittest.TestCase):
    def test_nearest_acceptable_expiry_wins(self):
        rows = (
            [_ce(22000, 50.0, expiry="25-Apr-2024")]
            + [_ce(22000, 60.0, expiry="30-May-2024")]
            + [_ce(22000, 70.0, expiry="27-Jun-2024")]
        )
        chain = spread.nifty_chain(rows, date(2024, 4, 16))
        # 16 Apr -> 25 Apr is 9 days (inside 7..21); the others are further out.
        self.assertEqual(spread.choose_expiry(chain, date(2024, 4, 16), (7, 21)), "2024-04-25")

    def test_expiries_outside_the_window_are_refused(self):
        chain = _chain({22000: 50.0}, expiry="30-May-2024")
        self.assertIsNone(spread.choose_expiry(chain, date(2024, 4, 16), (7, 21)))


class TestSelection(unittest.TestCase):
    def _select(self, chain, spot=22000.0, **kw):
        kw.setdefault("lot", 75)
        return spread.select_credit_spread(chain["2024-04-25"], spot, **kw)

    def test_short_strike_is_the_first_one_above_target(self):
        chain = _chain({22000: 200.0, 22300: 150.0, 22600: 90.0, 22900: 40.0})
        picked = self._select(chain)
        # 2% above 22000 is 22400, so the first available strike at or above it
        # is 22600 — and the wing is 22900, which must exist.
        self.assertEqual(picked["short_strike"], 22600.0)
        self.assertEqual(picked["long_strike"], 22900.0)

    def test_credit_is_the_difference_less_two_legs_of_spread(self):
        chain = _chain({22600: 80.0, 22900: 20.0})
        picked = self._select(chain, half_spread=2.0)
        self.assertAlmostEqual(picked["credit_gross_points"], 60.0)
        self.assertAlmostEqual(picked["credit_points"], 56.0)
        self.assertAlmostEqual(picked["credit_inr"], 56.0 * 75)

    def test_missing_wing_is_refused_by_name(self):
        chain = _chain({22600: 60.0})  # no 22900
        with self.assertRaises(spread.NoViableSpread) as ctx:
            self._select(chain)
        self.assertIn("no_wing_at_width", ctx.exception.rejections)

    def test_credit_below_the_floor_is_refused(self):
        # 10 points of credit on a 300 width is 3%, under the 15% floor.
        chain = _chain({22600: 12.0, 22900: 2.0})
        with self.assertRaises(spread.NoViableSpread) as ctx:
            self._select(chain, half_spread=1.0)
        self.assertIn("credit_below_floor", ctx.exception.rejections)

    def test_non_positive_credit_is_refused(self):
        chain = _chain({22600: 3.0, 22900: 9.0})  # inverted, credit negative
        with self.assertRaises(spread.NoViableSpread) as ctx:
            self._select(chain, half_spread=0.5)
        self.assertIn("credit_not_positive", ctx.exception.rejections)

    def test_max_loss_is_the_bounded_number_the_risk_rules_need(self):
        chain = _chain({22600: 80.0, 22900: 20.0})
        picked = self._select(chain, half_spread=2.0)
        # Width 300, credit 56, so 244 points of loss at lot 75, plus charges.
        self.assertAlmostEqual(picked["max_loss_points"], 244.0)
        self.assertGreater(picked["max_loss_inr"], 244.0 * 75)
        self.assertTrue(picked["max_loss_is_estimate"])


class TestSettlement(unittest.TestCase):
    def _settled(self, short_settle, long_settle, *, half_spread=2.0, lot=75,
                 index_settle=23000.0):
        chain = _chain({22600: 80.0, 22900: 20.0})
        picked = spread.select_credit_spread(
            chain["2024-04-25"], 22000.0, lot=lot, half_spread=half_spread
        )
        picked["short_settle"] = short_settle
        picked["long_settle"] = long_settle
        # The fixture's SETTLE_PR is the row's own close, which is nowhere near
        # an index level, so the plausibility bound is given a real one.
        picked["index_settle"] = index_settle
        return picked, spread.settle_spread(picked)

    def test_underlying_below_the_short_strike_keeps_the_whole_credit(self):
        _, r = self._settled(0.0, 0.0)
        # Both legs expire worthless, so the gross is the credit collected.
        self.assertAlmostEqual(r["expiry_value_points"], 0.0)
        self.assertAlmostEqual(r["gross_points"], 56.0)
        self.assertLess(r["net_pnl_inr"], r["gross_pnl_inr"])  # charges came off

    def test_between_the_strikes_loses_the_intrinsic(self):
        # Spot finished 100 points above the short strike: 100 points of intrinsic
        # against 36 of credit.
        _, r = self._settled(100.0, 0.0)
        self.assertAlmostEqual(r["expiry_value_points"], 100.0)
        self.assertAlmostEqual(r["gross_points"], 56.0 - 100.0)
        self.assertLess(r["net_pnl_inr"], 0)

    def test_above_the_wide_strike_loses_exactly_the_width_less_credit(self):
        _, r = self._settled(400.0, 100.0)
        self.assertAlmostEqual(r["expiry_value_points"], 300.0)  # capped at width
        self.assertAlmostEqual(r["gross_points"], 56.0 - 300.0)

    def test_settlement_value_cannot_go_below_zero(self):
        # Defensive: a higher-strike call settling above the lower one would
        # imply a negative spread value, which is not a thing that can be sold.
        _, r = self._settled(10.0, 40.0)
        self.assertGreaterEqual(r["expiry_value_points"], 0.0)


class TestReprice(unittest.TestCase):
    """The cost stress, pinned to the two mistakes that actually happened.

    Both of these produced a *plausible* wrong number rather than a crash, which
    is why they are tests and not comments.
    """

    def _spread(self, half=2.0):
        chain = _chain({22600: 80.0, 22900: 20.0})
        picked = spread.select_credit_spread(
            chain["2024-04-25"], 22000.0, lot=75, half_spread=half
        )
        # The fixture's SETTLE_PR is the row's own close, which is not an index
        # level; the plausibility bound needs one to check against.
        picked["index_settle"] = 23000.0
        return picked

    def test_reprice_only_moves_the_entry_side(self):
        s = self._spread()
        worse = spread.reprice(s, 3.0)
        self.assertAlmostEqual(worse["credit_points"], s["credit_points"] - 2.0)
        # The strikes, width and expiry are the trade; the cost is not.
        self.assertEqual(worse["short_strike"], s["short_strike"])
        self.assertEqual(worse["width_points"], s["width_points"])
        self.assertEqual(worse["expiry"], s["expiry"])

    def test_reprice_leaves_the_source_untouched(self):
        s = self._spread()
        before = s["credit_points"]
        spread.reprice(s, 9.0)
        self.assertEqual(s["credit_points"], before)

    def test_a_worse_fill_cannot_improve_a_trade(self):
        """The property that makes the ladder a stress test and not a filter.

        Repricing a *fixed* set of spreads wider can only cost more. When an
        earlier version re-ran the whole selection instead, the worse cost pushed
        marginal spreads under the credit floor, dropped the worst trades, and
        reported a *better* stressed expectancy — the exact opposite of what a
        stress test should show.
        """
        s = self._spread()
        s["short_settle"] = 0.0
        s["long_settle"] = 0.0
        base = spread.settle_spread(s)["net_pnl_inr"]
        worse = spread.reprice(s, 4.0)
        worse["short_settle"] = 0.0
        worse["long_settle"] = 0.0
        self.assertLess(spread.settle_spread(worse)["net_pnl_inr"], base)

    def test_settlement_must_be_passed_from_the_expiry_session(self):
        """Settling against the entry quotes is the bug, pinned as a number.

        A spread that expires at its own entry value books gross = -2 x
        half_spread on every trade, which reads as a small universal loss. That
        is what an earlier stress harness produced, and it is wrong: the expiry
        session's settlement prices are the only ones that describe the trade's
        end.
        """
        s = self._spread()
        s["short_settle"] = 0.0
        s["long_settle"] = 0.0
        expires_worthless = spread.settle_spread(s)
        self.assertGreater(expires_worthless["net_pnl_inr"], 0)

        # The same spread "settled" at its entry quotes.
        stale = dict(s)
        stale["short_settle"] = s["short_close"]
        stale["long_settle"] = s["long_close"]
        self.assertLess(spread.settle_spread(stale)["net_pnl_inr"], 0)


class TestChargeDirection(unittest.TestCase):
    def test_short_leg_pays_stt_on_the_sale_not_the_buy_back(self):
        """The subtle one. STT is on the sell side; a short sells first.

        `round_trip_charges` assumes buy-then-sell, so passing a short leg
        unswapped moves 0.125% of premium to the wrong side. Asserted against the
        rate constants rather than a hand-summed total, so the test states *why*
        the number is what it is.
        """
        lot = 75
        short = spread._charges(
            short_entry=50.0, short_exit=0.0, long_entry=20.0, long_exit=0.0, lot=lot
        )
        # A short leg sells at 50 and buys back at 0, so STT applies to 50 * lot
        # and stamp duty to nothing.
        stt = ledger.STT_SELL_PCT / 100 * 50.0 * lot
        exchange = ledger.EXCHANGE_PCT / 100 * (50.0 * lot + 0.0)
        brokerage = ledger.BROKERAGE_PER_ORDER * 2
        gst = ledger.GST_PCT / 100 * (brokerage + stt + exchange)
        self.assertAlmostEqual(
            short["short_leg"], brokerage + stt + exchange + gst, places=6
        )
        # And the wrong way round really is different, so the test has teeth.
        self.assertNotAlmostEqual(
            short["short_leg"],
            ledger.round_trip_charges(50.0, 0.0, lot)["total"],
            places=6,
        )

    def test_four_orders_are_charged(self):
        charges = spread._charges(
            short_entry=50.0, short_exit=10.0, long_entry=20.0, long_exit=0.0, lot=75
        )
        # Two legs, two orders each, INR 20 flat: 4 x 20 = 80 before the rest.
        self.assertGreaterEqual(charges["total"], 80.0)
        self.assertGreater(charges["total"], charges["short_leg"])

    def test_totals_agree_with_two_direct_calls(self):
        lot = 25
        c = spread._charges(
            short_entry=50.0, short_exit=10.0, long_entry=20.0, long_exit=0.0, lot=lot
        )
        a = ledger.round_trip_charges(10.0, 50.0, lot)   # short: swapped
        b = ledger.round_trip_charges(20.0, 0.0, lot)    # long: normal
        self.assertAlmostEqual(c["total"], a["total"] + b["total"])


class TestPutCreditSpread(unittest.TestCase):
    """The mirror image, which shares all of the arithmetic and none of the signs.

    A put credit spread differs in two places only: the short strike sits below
    spot with its wing below that, and a leg's intrinsic value is
    `strike - index`. Those two places are exactly where a copy of the call module
    drifts, so each is pinned here rather than trusted.
    """

    # Short 21500, wing 21200: a 300-point put spread at spot 22000, entered on a
    # 2% out-of-the-money short (21560 -> first strike at or below it).
    LEGS = {21200: 5.0, 21500: 90.0, 21800: 160.0}

    def _select(self, spot=22000.0, half_spread=2.0, lot=75, **kw):
        chain = _chain(self.LEGS, "PE")
        return spread.select_credit_spread(
            chain["2024-04-25"], spot, lot=lot, right="PE",
            half_spread=half_spread, **kw
        )

    def _settled(self, short_settle, long_settle, *, index_settle, half_spread=2.0):
        picked = self._select(half_spread=half_spread)
        picked["short_settle"] = short_settle
        picked["long_settle"] = long_settle
        picked["index_settle"] = index_settle
        return picked, spread.settle_spread(picked)

    def test_chain_returns_puts_only(self):
        rows = [_ce(22000, 50.0, option_type="PE"), _ce(22000, 60.0)]
        legs = spread.nifty_chain(rows, date(2024, 4, 16), "PE")["2024-04-25"]
        self.assertEqual([leg["close"] for leg in legs.values()], [50.0])

    def test_short_strike_is_the_first_one_below_target(self):
        picked = self._select()
        # 2% below 22000 is 21560, so the highest available strike at or below it
        # is 21500 — and the wing is 300 points further down, not up.
        self.assertEqual(picked["short_strike"], 21500.0)
        self.assertEqual(picked["long_strike"], 21200.0)
        self.assertAlmostEqual(picked["width_points"], 300.0)
        self.assertEqual(picked["right"], "PE")

    def test_credit_is_the_nearer_put_minus_the_further_one(self):
        picked = self._select(half_spread=2.0)
        # A put's value rises with its strike, so the short (21500) is worth more
        # than the wing (21200) and the credit is positive, same as a call.
        self.assertAlmostEqual(picked["credit_gross_points"], 85.0)
        self.assertAlmostEqual(picked["credit_points"], 81.0)
        self.assertAlmostEqual(picked["max_loss_points"], 219.0)

    def test_missing_wing_below_is_refused(self):
        chain = _chain({21500: 90.0}, "PE")
        with self.assertRaises(spread.NoViableSpread) as ctx:
            spread.select_credit_spread(
                chain["2024-04-25"], 22000.0, lot=75, right="PE"
            )
        self.assertIn("no_wing_at_width", ctx.exception.rejections)

    def test_index_above_the_short_strike_keeps_the_whole_credit(self):
        _, r = self._settled(0.0, 0.0, index_settle=22400.0)
        self.assertAlmostEqual(r["expiry_value_points"], 0.0)
        self.assertAlmostEqual(r["gross_points"], 81.0)
        self.assertGreater(r["net_pnl_inr"], 0)

    def test_index_between_the_strikes_loses_the_intrinsic(self):
        # 21400 is 100 below the short strike: 100 points of intrinsic against 81
        # of credit, so the trade loses — which is the whole point of the bound.
        _, r = self._settled(100.0, 0.0, index_settle=21400.0)
        self.assertAlmostEqual(r["expiry_value_points"], 100.0)
        self.assertAlmostEqual(r["gross_points"], 81.0 - 100.0)
        self.assertLess(r["net_pnl_inr"], 0)

    def test_index_below_the_wing_loses_the_width_less_the_credit(self):
        _, r = self._settled(500.0, 200.0, index_settle=21000.0)
        self.assertAlmostEqual(r["expiry_value_points"], 300.0)
        self.assertAlmostEqual(r["gross_points"], 81.0 - 300.0)

    def test_a_deep_itm_put_is_accepted(self):
        """The bound has to be the put's intrinsic, not the call's.

        At an index of 21000 a 21500 put is worth 500. The call formula computes
        `max(0, 21000 - 21500) = 0` for that leg, so it would refuse a legitimate
        expiry price as implausible and the put run would report no trades.
        """
        _, r = self._settled(500.0, 200.0, index_settle=21000.0)
        self.assertGreater(r["expiry_value_points"], 0)

    def test_a_put_leg_stamped_with_the_index_is_refused(self):
        """The SETTLE_PR fault, seen from the put side.

        `SETTLE_PR` holds the index, so a leg read from it values every put at
        ~22000 against an intrinsic of at most 21500. That is not a premium, and
        it must raise rather than book.
        """
        with self.assertRaises(spread.ImplausibleSettlement):
            self._settled(22000.0, 22000.0, index_settle=22000.0)

    def test_an_out_of_the_money_put_with_residual_value_is_accepted(self):
        """An OTM put can still trade for a few points on expiry day."""
        _, r = self._settled(3.0, 0.5, index_settle=22400.0)
        self.assertAlmostEqual(r["expiry_value_points"], 2.5)

    def test_settlement_refuses_a_spread_without_a_right(self):
        """No default to "CE": an unnamed right would settle with the wrong sign.

        The formula happens to be the same for both rights, but the plausibility
        bound is not, and a missing right means the spread was built by something
        that is not `select_credit_spread`. Loud beats convenient.
        """
        picked = self._select()
        picked["short_settle"] = 0.0
        picked["long_settle"] = 0.0
        picked["index_settle"] = 22400.0
        del picked["right"]
        with self.assertRaises(KeyError):
            spread.settle_spread(picked)

    def test_a_misspelled_right_raises_rather_than_returning_an_empty_chain(self):
        """An empty chain reads as NO_TRADE, which blames the market for a typo."""
        with self.assertRaises(ValueError):
            spread.nifty_chain([_ce(22000, 50.0)], date(2024, 4, 16), "PUT")
        with self.assertRaises(ValueError):
            spread.select_credit_spread({22000: {}}, 22000.0, lot=75, right="CALL")
        # Surrounding whitespace is not a misspelling, so it is tolerated.
        self.assertEqual(spread._check_right(" pe "), "PE")

    def test_a_put_backtest_settles_instead_of_booking_every_credit(self):
        """End to end, because the failure mode is a plausible lifetime total.

        One put spread is opened on 16-Apr and the index falls through both
        strikes by expiry. The run must book a loss of roughly the width less the
        credit. A copy that settled with the wrong sign, or a harness that settled
        against the entry quotes, would report a winner on every trade instead.
        """
        entry_rows = [
            _ce(k, price, option_type="PE", settle=22000.0)
            for k, price in self.LEGS.items()
        ]
        expiry_rows = [
            _ce(21200, 200.0, option_type="PE", expiry="25-Apr-2024", settle=21000.0),
            _ce(21500, 500.0, option_type="PE", expiry="25-Apr-2024", settle=21000.0),
        ]
        sessions = [
            {
                "date": date(2024, 4, 16),
                "rows": entry_rows,
                "index": [{"close": 22000.0}],
            },
            {
                "date": date(2024, 4, 25),
                "rows": expiry_rows,
                "index": [{"close": 21000.0}],
            },
        ]
        run = spread.run_spread_backtest(
            sessions,
            [{"symbol": "NIFTY", "from": "2020-01-01", "lot": 75}],
            right="PE",
        )
        self.assertEqual(len(run["trades"]), 1)
        trade = run["trades"][0]
        self.assertAlmostEqual(trade["width_points"], 300.0)
        self.assertLess(trade["net_pnl_inr"], 0)
        # 300 width, 81 credit, plus charges — the bounded worst case, not a win.
        self.assertAlmostEqual(trade["gross_pnl_inr"], (81.0 - 300.0) * 75)


if __name__ == "__main__":
    unittest.main()
