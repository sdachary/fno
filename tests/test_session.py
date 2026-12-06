"""Tests for the one shared session builder (KAN-196)."""

import unittest
from datetime import date
from unittest.mock import patch

from fno import session


CONDITIONS = {
    "config_version": "session-test-v1", "dte_min": 3, "dte_max": 21,
    "flux": {"macd_weight": 0.2, "rsi_weight": 0.2,
             "breadth_weight": 0.2, "volume_weight": 0.3},
    "bias_thresholds": {"strong_bullish_momentum": 0.7, "bullish_momentum": 0.3,
                        "bearish_momentum": -0.3, "strong_bearish_momentum": -0.7},
}
ROWS = [{
    "SYMBOL": "NIFTY", "OPTION_TYP": "CE", "EXPIRY_DT": "08-Jan-2024",
    "STRIKE_PR": "15000", "CLOSE": "100", "CONTRACTS": "1000",
    "OPEN_INT": "100", "CHG_IN_OI": "0", "OPEN": "100", "HIGH": "120", "LOW": "90",
}]
BARS = [{"date": (date(2024, 1, 1) - __import__("datetime").timedelta(days=60 - i)).isoformat(),
         "close": 15000.0 + i, "high": 15010.0, "low": 14990.0, "volume": 1000.0}
        for i in range(60)]


class TestSharedSession(unittest.TestCase):
    def test_builds_chain_window_and_features_in_one_shape(self):
        built = session.build_session(date(2024, 1, 1), index_bars=BARS,
                                      rows=ROWS, conditions=CONDITIONS,
                                      index_changes=[1.0, -1.0])
        self.assertEqual(built["nearest_dte"], 7)
        self.assertEqual(len(built["chain"]), 1)
        self.assertEqual(built["features"]["breadth"], 0.5)
        self.assertEqual(built["features"]["dte"], 7)
        self.assertEqual(built["next_rows"], [])

    def test_no_expiry_in_window_leaves_nearest_none(self):
        built = session.build_session(date(2024, 1, 1), index_bars=BARS,
                                      rows=ROWS, conditions={
                                          "dte_min": 30, "dte_max": 40,
                                          "flux": CONDITIONS["flux"],
                                          "bias_thresholds": CONDITIONS["bias_thresholds"],
                                      })
        self.assertIsNone(built["nearest_dte"])
        self.assertIsNone(built["features"]["dte"])

    def test_backtest_uses_the_shared_builder(self):
        from fno import backtest
        with patch.object(backtest, "build_session", wraps=session.build_session) as call:
            backtest.run_backtest(
                sessions=[{"date": date(2024, 1, 1), "index": BARS, "rows": ROWS,
                           "next_rows": ROWS}],
                conditions=CONDITIONS, risk_inr=850.0,
                lot_timeline=[{"symbol": "NIFTY", "from": "2020-01-01", "lot": 25}],
                capital_inr=100000.0, half_spread=0.5, slippage=0.5, stop_pct=0.03,
            )
        self.assertTrue(call.called)


if __name__ == "__main__":
    unittest.main()
