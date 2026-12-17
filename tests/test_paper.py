"""Settling a paper trade must reuse the backtest's exits and never edit history."""

import pathlib
import sys
import unittest
from datetime import date

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from fno import books, paper  # noqa: E402

DAY = date(2024, 7, 18)
NEXT = date(2024, 7, 19)
CONTRACT = "2024-07-20 150.0 CE"  # the book stores ISO expiry, the archive uses 20-Jul-2024

ROW = {
    "INSTRUMENT": "OPTIDX", "SYMBOL": "NIFTY", "EXPIRY_DT": "20-Jul-2024",
    "STRIKE_PR": "150.0", "OPTION_TYP": "CE", "OPEN": "13.0", "HIGH": "14.0",
    "LOW": "12.9", "CLOSE": "13.0", "CONTRACTS": "5000", "SETTLE_PR": "13.0",
    "OPEN_INT": "10000", "CHG_IN_OI": "500",
}


def session(day, **prices):
    return {"date": day, "rows": [dict(ROW, **prices)]}


def entry():
    return {
        "date": DAY.isoformat(), "provenance": "system", "suggestion": "TAKE",
        "action": "TAKE", "config_version": "v1", "net_pnl_inr": None,
        "contract": CONTRACT, "system_contract": CONTRACT,
        "entry_fill": 13.0, "lot": 25,
    }


def settle(book, sessions):
    return paper.settle_open_positions(
        book, sessions, stop_pct=0.03, target_inr=200.0, slippage=0.5)


class PaperSettlement(unittest.TestCase):
    def test_target_exit_is_appended_as_a_new_row(self):
        book = [entry()]
        sessions = [session(DAY), session(NEXT, HIGH="22.0", LOW="13.0", CLOSE="21.0")]
        closes = settle(book, sessions)
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]["exit_reason"], "target")
        self.assertEqual(closes[0]["settlement_of"], f"{DAY.isoformat()}|{CONTRACT}")
        self.assertIsNotNone(closes[0]["net_pnl_inr"])
        self.assertEqual(closes[0]["ledger"]["exit_fill"], 20.5)  # bid 21.0 minus 0.5 slippage
        self.assertIsNone(book[0]["net_pnl_inr"])  # the entry was not edited

    def test_stop_is_checked_before_target(self):
        closes = settle([entry()], [
            session(DAY), session(NEXT, HIGH="22.0", LOW="12.0", CLOSE="12.5"),
        ])
        self.assertEqual(closes[0]["exit_reason"], "stop")

    def test_no_successor_bar_keeps_the_trade_open(self):
        self.assertEqual(settle([entry()], [session(DAY)]), [])

    def test_settling_twice_appends_nothing(self):
        book = [entry()]
        sessions = [session(DAY), session(NEXT, HIGH="22.0", LOW="13.0", CLOSE="21.0")]
        closes = settle(book, sessions)
        self.assertEqual(settle(book + closes, sessions), [])

    def test_settled_trades_count_as_closed_without_double_counting_decisions(self):
        book = [entry()]
        sessions = [session(DAY), session(NEXT, HIGH="22.0", LOW="13.0", CLOSE="21.0")]
        closes = settle(book, sessions)
        full = book + closes
        ok, reasons = books.validate_book(full)
        self.assertTrue(ok, reasons)
        metrics = books.system_metrics(full)
        self.assertEqual(metrics["closed_trades"], 1)
        self.assertEqual(metrics["net_expectancy"], closes[0]["net_pnl_inr"])
        summary = books.divergence_summary(full)
        self.assertEqual(summary["counts"]["followed"], 1)
        self.assertEqual(summary["counts"]["aligned_no_trade"], 0)


if __name__ == "__main__":
    unittest.main()
