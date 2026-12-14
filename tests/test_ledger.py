import unittest
from datetime import date

from fno.ledger import (
    equity_round_trip_charges,
    equity_settlement_charges,
    round_trip_charges,
    settle,
    settle_equity,
    settle_on,
)

# The lot sizes derived from the bhavcopy, as of 2026-09-29. Only the change
# points matter here; the ledger just has to honour whatever the timeline says.
TIMELINE = [
    {"symbol": "NIFTY", "from": "2021-01-01", "lot": 75},
    {"symbol": "NIFTY", "from": "2021-05-28", "lot": 50},
    {"symbol": "NIFTY", "from": "2024-04-26", "lot": 25},
    {"symbol": "BANKNIFTY", "from": "2021-01-01", "lot": 25},
    {"symbol": "BANKNIFTY", "from": "2023-05-26", "lot": 15},
]


class TestCharges(unittest.TestCase):
    def test_the_documented_inr_800_round_trip_is_reproduced(self):
        # GUARDRAILS.md states ~INR 49 of charges on an INR 800 position. If the
        # rates here drift from that, the target arithmetic in the docs and the
        # "skip under INR 150 net" rule stop meaning anything.
        charges = round_trip_charges(32.0, 32.0, 25)  # 32 x 25 = INR 800
        self.assertAlmostEqual(charges["total"], 49.18, places=2)
        self.assertAlmostEqual(charges["brokerage"], 40.0, places=2)
        self.assertAlmostEqual(charges["stt"], 1.0, places=2)
        self.assertAlmostEqual(charges["gst"], 7.50, places=2)

    def test_brokerage_is_flat_so_a_small_trade_is_charged_harder(self):
        # This is why the owner was told to skip trades targeting under ~INR 150
        # net: the fixed part does not shrink with position size, so the charge
        # as a share of turnover collapses as the trade grows. A INR 100 option
        # loses nearly half its cost to charges; a INR 4,000 one loses 1.4%.
        small = round_trip_charges(4.0, 4.0, 25)["total"]  # INR 100 position
        large = round_trip_charges(160.0, 160.0, 25)["total"]  # INR 4,000
        self.assertAlmostEqual(small, 47.45, places=2)
        self.assertAlmostEqual(large, 57.11, places=2)
        self.assertAlmostEqual(small / (4.0 * 25), 0.4745, places=3)
        self.assertAlmostEqual(large / (160.0 * 25), 0.0143, places=3)
        self.assertGreater(small / (4.0 * 25), large / (160.0 * 25))

    def test_only_one_side_pays_stt_and_stamp(self):
        charges = round_trip_charges(32.0, 32.0, 25)
        turnover = 32.0 * 25
        self.assertAlmostEqual(charges["stt"], 0.00125 * turnover, places=6)
        self.assertAlmostEqual(charges["stamp"], 0.00015 * turnover, places=6)
        # Exchange is on premium, both sides.
        self.assertAlmostEqual(charges["exchange"], 0.00035 * 2 * turnover, places=6)

    def test_gst_is_on_the_charges_not_the_premium(self):
        charges = round_trip_charges(32.0, 32.0, 25)
        taxed = (
            charges["brokerage"]
            + charges["stt"]
            + charges["exchange"]
            + charges["stamp"]
        )
        self.assertAlmostEqual(charges["gst"], 0.18 * taxed, places=6)


class TestEquityCharges(unittest.TestCase):
    RATES = {
        "brokerage_per_order_inr": 0.0,
        "stt_sell_pct": 0.1,
        "exchange_pct": 0.00297,
        "sebi_pct": 0.0001,
        "stamp_buy_pct": 0.015,
        "gst_pct": 18.0,
    }

    def test_equity_turnover_is_charged_on_both_sides(self):
        charges = equity_round_trip_charges(100.0, 101.0, 100, self.RATES)
        self.assertAlmostEqual(charges["stt"], 10.1)
        self.assertAlmostEqual(charges["stamp"], 1.5)
        self.assertGreater(charges["exchange"], 0.0)
        self.assertGreater(charges["sebi"], 0.0)

    def test_equity_loss_includes_the_round_trip(self):
        row = settle_equity(
            entry_fill=100.0,
            exit_fill=99.8,
            stop_fill=99.8,
            quantity=100,
            rates=self.RATES,
        )
        self.assertAlmostEqual(row["gross_pnl_inr"], -20.0)
        self.assertLess(row["net_pnl_inr"], row["gross_pnl_inr"])
        self.assertGreater(row["max_loss_inr"], 20.0)

    def test_short_equity_profits_when_price_falls_and_stt_is_on_entry(self):
        charges = equity_round_trip_charges(
            100.0, 99.0, 100, self.RATES, side="short"
        )
        self.assertAlmostEqual(charges["stt"], 10.0)
        self.assertAlmostEqual(charges["stamp"], 1.485)
        row = settle_equity(
            entry_fill=100.0,
            exit_fill=99.0,
            stop_fill=101.0,
            quantity=100,
            rates=self.RATES,
            side="short",
        )
        self.assertAlmostEqual(row["gross_pnl_inr"], 100.0)
        self.assertGreater(row["net_pnl_inr"], 0.0)
        self.assertEqual(row["side"], "short")

    def test_partial_equity_exit_charges_three_orders_and_actual_turnover(self):
        rates = dict(self.RATES)
        rates["brokerage_per_order_inr"] = 5.0
        charges = equity_settlement_charges(
            100.0,
            100,
            [(110.0, 50), (112.0, 50)],
            rates,
        )
        self.assertAlmostEqual(charges["brokerage"], 15.0)
        self.assertAlmostEqual(charges["stt"], 11.1)
        self.assertAlmostEqual(charges["stamp"], 1.5)

    def test_zero_equity_fill_is_refused(self):
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            equity_round_trip_charges(0.0, 101.0, 100, self.RATES)

    def test_boolean_equity_rate_is_refused(self):
        rates = dict(self.RATES)
        rates["sebi_pct"] = True
        with self.assertRaisesRegex(ValueError, "invalid equity charge rates"):
            equity_round_trip_charges(100.0, 101.0, 100, rates)

    def test_missing_equity_rate_is_refused(self):
        rates = dict(self.RATES)
        del rates["sebi_pct"]
        with self.assertRaisesRegex(ValueError, "invalid equity charge rates"):
            equity_round_trip_charges(100.0, 101.0, 100, rates)


class TestSettle(unittest.TestCase):
    def test_a_long_option_loses_at_most_its_premium_plus_charges(self):
        row = settle(entry_ask=30.0, exit_bid=28.0, lot=25, slippage=0.5)
        # Entry lifted, exit hit, so both legs pay half a point against us.
        self.assertAlmostEqual(row["entry_fill"], 30.5)
        self.assertAlmostEqual(row["exit_fill"], 27.5)
        self.assertAlmostEqual(row["gross_pnl_inr"], -75.0)
        # Charges always make the net worse; they are never a rebate.
        self.assertAlmostEqual(row["net_pnl_inr"], -75.0 - row["charges"]["total"])

    def test_a_total_loss_is_exactly_the_premium_plus_the_round_trip(self):
        # The ceiling the risk rules have to bound. An option expiring worthless
        # is the worst a long option can do, and the loss must equal the stated
        # max loss rather than something slightly past it.
        row = settle(entry_ask=30.0, exit_bid=0.0, lot=25, slippage=0.0)
        self.assertEqual(row["exit_fill"], 0.0)
        self.assertAlmostEqual(row["net_pnl_inr"], -row["max_loss_inr"])
        self.assertAlmostEqual(
            row["max_loss_inr"], 30.0 * 25 + row["charges"]["total"]
        )
        # A zero exit premium drops the sell-side charges but keeps the fixed
        # brokerage and the buy-side stamp, so the loss is still not just the
        # premium.
        self.assertGreater(row["charges"]["total"], 40.0)

    def test_no_loss_can_exceed_the_stated_max_loss(self):
        for exit_bid in (0.0, 1.0, 15.0, 29.0, 30.0, 60.0):
            row = settle(entry_ask=30.0, exit_bid=exit_bid, lot=25, slippage=0.5)
            self.assertGreaterEqual(row["net_pnl_inr"], -row["max_loss_inr"] - 1e-9)

    def test_an_inexperienced_fill_cannot_beat_the_mid_price(self):
        # Booking the mid would book a spread nobody can capture.
        mid_in, mid_out = 30.0, 28.0
        mid_booking = (mid_out - mid_in) * 25
        row = settle(entry_ask=mid_in, exit_bid=mid_out, lot=25, slippage=0.0)
        self.assertAlmostEqual(row["gross_pnl_inr"], mid_booking)

        with_slip = settle(entry_ask=mid_in, exit_bid=mid_out, lot=25, slippage=1.0)
        self.assertLess(with_slip["gross_pnl_inr"], mid_booking)

    def test_slippage_is_required_to_be_nonnegative(self):
        for bad in (-1.0, float("nan"), float("inf"), "1", True, None):
            with self.assertRaises(ValueError):
                settle(entry_ask=30.0, exit_bid=28.0, lot=25, slippage=bad)

    def test_a_sell_fills_above_zero_not_below_it(self):
        # A bid under the slippage cannot produce a negative option price, and
        # a negative exit price would silently invent a profit on a total loss.
        row = settle(entry_ask=1.0, exit_bid=0.5, lot=25, slippage=5.0)
        self.assertEqual(row["exit_fill"], 0.0)
        self.assertLess(row["net_pnl_inr"], 0)

    def test_invalid_premiums_and_lots_are_refused(self):
        for bad in (-1.0, float("nan"), "32", True, None):
            with self.assertRaises(ValueError):
                settle(entry_ask=bad, exit_bid=28.0, lot=25, slippage=0.0)
            with self.assertRaises(ValueError):
                settle(entry_ask=30.0, exit_bid=bad, lot=25, slippage=0.0)
        for bad in (0, -25, 2.5, "25", True, None):
            with self.assertRaises(ValueError):
                settle(entry_ask=30.0, exit_bid=28.0, lot=bad, slippage=0.0)

    def test_the_row_carries_the_fields_the_books_need(self):
        row = settle(
            entry_ask=30.0,
            exit_bid=34.0,
            lot=25,
            slippage=0.5,
            symbol="NIFTY",
            trade_date="2024-07-05",
        )
        for key in ("net_pnl_inr", "max_loss_inr", "date", "symbol", "lot"):
            self.assertIn(key, row)
        # A clean winner: above the entry fill and profitable net of charges.
        self.assertGreater(row["net_pnl_inr"], 0)


class TestSettleOnTimeline(unittest.TestCase):
    def test_the_lot_in_force_on_the_day_is_used(self):
        row = settle_on(
            TIMELINE,
            "NIFTY",
            "2022-06-01",
            entry_ask=10.0,
            exit_bid=12.0,
            slippage=0.0,
        )
        self.assertEqual(row["lot"], 50)

    def test_using_todays_lot_for_a_2022_trade_would_be_wrong_by_2x(self):
        row = settle_on(
            TIMELINE,
            "NIFTY",
            "2022-06-01",
            entry_ask=10.0,
            exit_bid=10.0,
            slippage=0.0,
        )
        self.assertEqual(row["lot"], 50)
        # At today's 25 the cost would look like half, so every P&L in the
        # backtest would be scaled wrong.
        self.assertAlmostEqual(row["cost_inr"], 500.0)

    def test_a_date_before_the_timeline_is_refused_not_guessed(self):
        with self.assertRaises(ValueError) as ctx:
            settle_on(
                TIMELINE,
                "NIFTY",
                "2020-12-01",
                entry_ask=10.0,
                exit_bid=12.0,
                slippage=0.0,
            )
        self.assertIn("does not cover", str(ctx.exception))

    def test_an_unknown_symbol_is_refused(self):
        with self.assertRaises(ValueError):
            settle_on(
                TIMELINE,
                "FINNIFTY",
                "2024-07-05",
                entry_ask=10.0,
                exit_bid=12.0,
                slippage=0.0,
            )

    def test_a_malformed_date_is_refused(self):
        with self.assertRaises(ValueError):
            settle_on(
                TIMELINE,
                "NIFTY",
                "05-07-2024",
                entry_ask=10.0,
                exit_bid=12.0,
                slippage=0.0,
            )

    def test_the_regime_boundary_day_itself_takes_the_new_lot(self):
        before = settle_on(
            TIMELINE, "NIFTY", "2024-04-25", entry_ask=10.0, exit_bid=10.0, slippage=0.0
        )
        on = settle_on(
            TIMELINE, "NIFTY", "2024-04-26", entry_ask=10.0, exit_bid=10.0, slippage=0.0
        )
        self.assertEqual(before["lot"], 50)
        self.assertEqual(on["lot"], 25)
        self.assertEqual(date.fromisoformat("2024-04-26"), date(2024, 4, 26))


if __name__ == "__main__":
    unittest.main()
