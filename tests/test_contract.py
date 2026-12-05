import unittest

from fno.contract import NoViableContract, max_affordable_premium, select_contract
from fno.ledger import settle

LOT = 25
RISK = 800.0
SLIPPAGE = 0.5


def cand(strike, ask, bid, volume=5000, dte=7, right="CE", expiry="2024-07-11"):
    """A candidate quote. Bid/ask rather than a single price on purpose."""
    return {
        "strike": strike,
        "expiry": expiry,
        "dte": dte,
        "right": right,
        "ask": ask,
        "bid": bid,
        "volume": volume,
        "open_interest": 999999,  # deliberately huge; see the OI-is-not-liquidity test
    }


def pick(candidates, **overrides):
    kwargs = dict(
        lot=LOT,
        risk_inr=RISK,
        slippage=SLIPPAGE,
        stop_pct=0.5,
        min_volume=100,
    )
    kwargs.update(overrides)
    return select_contract(candidates, **kwargs)


class TestStopSlippage(unittest.TestCase):
    def test_defaults_to_entry_slippage_and_can_be_overridden(self):
        chosen = pick([cand(15000, 31.0, 30.5)], stop_pct=0.1, risk_inr=5000.0)
        baseline = chosen["stop_loss_inr"]
        lower = pick([cand(15000, 31.0, 30.5)], stop_pct=0.1,
                     risk_inr=5000.0, stop_slippage=0.0)["stop_loss_inr"]
        higher = pick([cand(15000, 31.0, 30.5)], stop_pct=0.1,
                      risk_inr=5000.0, stop_slippage=1.0)["stop_loss_inr"]
        self.assertLess(lower, baseline)
        self.assertGreater(higher, baseline)

    def test_negative_stop_slippage_is_refused(self):
        with self.assertRaises(ValueError):
            pick([cand(15000, 31.0, 30.5)], stop_slippage=-1.0, risk_inr=5000.0)


class TestRiskLimitBindsMaxLoss(unittest.TestCase):
    def test_a_position_costing_exactly_the_limit_is_refused(self):
        # The finding this module exists for. A ticket of INR 800 has a maximum
        # loss of INR 849.18, so sizing to cost overshoots the stated limit.
        over = settle(entry_ask=32.0, exit_bid=32.0, lot=LOT, slippage=0.0)
        self.assertAlmostEqual(over["cost_inr"], 800.0, places=6)
        self.assertGreater(over["max_loss_inr"], RISK)
        self.assertAlmostEqual(over["max_loss_inr"], 849.18, places=2)

        with self.assertRaises(NoViableContract) as ctx:
            pick([cand(24000, 32.0, 31.5)])
        self.assertEqual(ctx.exception.reasons["max_loss_over_limit"], 1)

    def test_the_affordable_premium_is_lower_than_the_limit_suggests(self):
        # The doc had said INR 800 at lot 25 buys a premium up to INR 32. Under
        # the max-loss reading it buys about INR 30.
        self.assertAlmostEqual(800.0 / LOT, 32.0)
        self.assertAlmostEqual(max_affordable_premium(RISK, LOT), 30.04, places=2)

    def test_the_affordable_premium_depends_on_the_lot_in_force(self):
        # Which is why the selector takes the lot rather than a fixed premium.
        # A bigger lot buys a cheaper option, so the same rupee risk reaches a
        # smaller premium. The reverse of what the chain looks like quoted.
        self.assertLess(max_affordable_premium(RISK, 75), max_affordable_premium(RISK, 50))
        self.assertLess(max_affordable_premium(RISK, 50), max_affordable_premium(RISK, 25))
        self.assertLess(max_affordable_premium(RISK, 25), max_affordable_premium(RISK, 15))

    def test_slipside_reduces_what_is_affordable(self):
        # Paying half a point on entry is a real cost against the limit, not a
        # rounding detail.
        self.assertLess(
            max_affordable_premium(RISK, LOT, slippage=1.0),
            max_affordable_premium(RISK, LOT, slippage=0.0),
        )

    def test_whatever_is_returned_respects_the_limit(self):
        for ask in (5.0, 12.0, 20.0, 26.0, 29.0):
            chosen = pick([cand(24000, ask, ask - 0.5)])
            self.assertLessEqual(chosen["max_loss_inr"], RISK)
            self.assertLessEqual(chosen["cost_inr"], RISK)

    def test_slippage_itself_can_push_a_quote_over_the_limit(self):
        # An ask of 30.0 is under the 30.04 ceiling on paper, but paying half a
        # point to lift it lands the loss at about 810.
        self.assertLess(30.0, max_affordable_premium(RISK, LOT))
        with self.assertRaises(NoViableContract) as ctx:
            pick([cand(24000, 30.0, 29.5)])
        self.assertEqual(ctx.exception.reasons["max_loss_over_limit"], 1)


class TestSelection(unittest.TestCase):
    def test_the_dearest_affordable_contract_wins(self):
        # Closest to the money, so the smallest move to the target.
        chosen = pick([cand(23800, 8.0, 7.5), cand(24000, 25.0, 24.5), cand(24200, 18.0, 17.5)])
        self.assertEqual(chosen["strike"], 24000)
        self.assertAlmostEqual(chosen["entry_fill"], 25.5)

    def test_the_cheaper_strike_is_not_picked_even_though_it_is_affordable(self):
        chosen = pick([cand(23000, 6.0, 5.5), cand(24100, 22.0, 21.5)])
        self.assertEqual(chosen["strike"], 24100)

    def test_required_move_falls_as_the_strike_gets_dearer(self):
        # The lottery-ticket argument: a cheap strike needs a far bigger
        # percentage gain, so it is a worse bet even though it is affordable.
        cheap = pick([cand(23000, 6.0, 5.5)])
        dear = pick([cand(24000, 25.0, 24.5)])
        self.assertGreater(cheap["required_move_pct"], dear["required_move_pct"])

    def test_open_interest_does_not_rescue_an_untraded_strike(self):
        # The proven liquidity test: volume, not OI. Every candidate here has
        # OI 999999 and the deep one trades nothing.
        chosen = pick([cand(24000, 25.0, 24.5, volume=5000), cand(22500, 4.0, 3.5, volume=0)])
        self.assertEqual(chosen["strike"], 24000)
        self.assertEqual(chosen["rejected"]["illiquid"], 1)

        # With only the deep untraded strike left, the correct answer is no
        # trade rather than falling back to it.
        with self.assertRaises(NoViableContract) as ctx:
            pick([cand(22500, 4.0, 3.5, volume=0)])
        self.assertEqual(ctx.exception.reasons["illiquid"], 1)

    def test_volume_floor_is_exactly_respected(self):
        chosen = pick([cand(24000, 25.0, 24.5, volume=100)], min_volume=100)
        self.assertEqual(chosen["volume"], 100)
        with self.assertRaises(NoViableContract):
            pick([cand(24000, 25.0, 24.5, volume=99)], min_volume=100)


class TestExpiryWindow(unittest.TestCase):
    def test_expiries_outside_the_window_are_rejected(self):
        for dte in (0, 1, 2, 30, 60):
            with self.assertRaises(NoViableContract) as ctx:
                pick([cand(24000, 25.0, 24.5, dte=dte)])
            self.assertEqual(ctx.exception.reasons["outside_expiry_window"], 1)

    def test_the_window_bounds_are_inclusive(self):
        for dte in (3, 21):
            pick([cand(24000, 25.0, 24.5, dte=dte)])

    def test_a_nearer_expiry_wins_a_tie_on_premium(self):
        # Same money, less time to decay against a long premium.
        chosen = pick([cand(24000, 25.0, 24.5, dte=21), cand(24000, 25.0, 24.5, dte=3)])
        self.assertEqual(chosen["dte"], 3)

    def test_nonsense_dte_bounds_are_refused(self):
        for lo, hi in ((-1, 5), (10, 5), (5, 5.5)):
            with self.assertRaises(ValueError):
                pick([cand(24000, 25.0, 24.5)], min_dte=lo, max_dte=hi)


class TestNetFloor(unittest.TestCase):
    def test_a_target_that_cannot_clear_the_net_floor_is_rejected(self):
        # Cheapest possible position: the fixed brokerage eats most of a small
        # target, so the net never reaches INR 150.
        with self.assertRaises(NoViableContract) as ctx:
            pick([cand(23000, 2.0, 1.5)], target_inr=100.0, min_net_inr=150.0)
        self.assertEqual(ctx.exception.reasons["target_under_net_floor"], 1)

    def test_a_full_target_clears_the_floor_on_a_normal_position(self):
        chosen = pick([cand(24000, 25.0, 24.5)], target_inr=450.0, min_net_inr=150.0)
        self.assertGreater(chosen["net_target_inr"], 150.0)
        # Net is gross minus exactly one round trip.
        self.assertAlmostEqual(
            chosen["net_target_inr"],
            chosen["gross_target_inr"] - chosen["charges"]["total"],
        )

    def test_the_net_floor_is_compared_against_net_not_gross(self):
        # The floor is INR 150 NET. A trade with a 450 gross target has about
        # 401 net, so it clears; the same trade is judged on the net figure, and
        # a floor set at the gross number can never be met by anything.
        chosen = pick([cand(24000, 25.0, 24.5)], min_net_inr=150.0)
        self.assertLess(chosen["net_target_inr"], chosen["gross_target_inr"])
        self.assertAlmostEqual(
            chosen["net_target_inr"], 450.0 - chosen["charges"]["total"]
        )
        with self.assertRaises(NoViableContract):
            pick([cand(24000, 25.0, 24.5)], min_net_inr=450.0)


class TestOutput(unittest.TestCase):
    def test_the_row_carries_everything_the_plan_asks_for(self):
        # strike, expiry, entry, stop, target, max loss in rupees.
        chosen = pick([cand(24000, 25.0, 24.5, right="CE", expiry="2024-07-11")])
        for key in (
            "strike",
            "expiry",
            "entry_fill",
            "stop_premium",
            "stop_loss_inr",
            "target_premium",
            "gross_target_inr",
            "net_target_inr",
            "max_loss_inr",
        ):
            self.assertIn(key, chosen)
        self.assertIn("2024-07-11", chosen["contract"])
        self.assertIn("CE", chosen["contract"])

    def test_the_stop_is_a_premium_fraction_and_loses_less_than_a_total_loss(self):
        chosen = pick([cand(24000, 25.0, 24.5)], stop_pct=0.5)
        self.assertAlmostEqual(chosen["stop_premium"], chosen["entry_fill"] * 0.5)
        # The stop is the plan; the maximum loss is the bound. A gap through the
        # stop still loses the premium, so the limit has to cover that.
        self.assertLess(chosen["stop_loss_inr"], chosen["max_loss_inr"])

    def test_stop_pct_must_be_a_fraction(self):
        for bad in (0.0, 1.0, -0.5, 50, "0.5", True, None):
            with self.assertRaises(ValueError):
                pick([cand(24000, 25.0, 24.5)], stop_pct=bad)

    def test_rejection_counts_are_reported_for_the_no_trade_state(self):
        with self.assertRaises(NoViableContract) as ctx:
            pick(
                [
                    cand(24000, 32.0, 31.5, volume=0),      # illiquid
                    cand(24100, 32.0, 31.5, dte=40),        # over the risk limit, wrong expiry
                ]
            )
        self.assertEqual(ctx.exception.reasons["illiquid"], 1)
        self.assertEqual(ctx.exception.reasons["outside_expiry_window"], 1)
        # The message has to be renderable on the page as the No-trade state.
        self.assertIn("illiquid", str(ctx.exception))

    def test_bad_risk_and_volume_bounds_are_refused(self):
        for bad in (0.0, -100.0):
            with self.assertRaises(ValueError):
                pick([cand(24000, 25.0, 24.5)], risk_inr=bad)
        with self.assertRaises(ValueError):
            pick([cand(24000, 25.0, 24.5)], min_volume=-1)

    def test_an_empty_chain_is_a_no_trade_not_a_crash(self):
        with self.assertRaises(NoViableContract) as ctx:
            pick([])
        self.assertEqual(sum(ctx.exception.reasons.values()), 0)


if __name__ == "__main__":
    unittest.main()
