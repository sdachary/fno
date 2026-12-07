"""Offline tests for the label set builder (ground truth for the research loop)."""

import unittest
from datetime import date, timedelta

from fno import labels

# One contract expiring after the whole fixture window, so the forward walker
# finds its bar in every later session.
EXPIRY = date(2024, 1, 8)


def option_row(day: date, *, volume: str, high: str, low: str, close: str) -> dict[str, str]:
    expiry = EXPIRY
    return {
        "SYMBOL": "NIFTY",
        "OPTION_TYP": "CE",
        "EXPIRY_DT": expiry.strftime("%d-%b-%Y"),
        "STRIKE_PR": "15000",
        "OPEN": close,
        "HIGH": high,
        "LOW": low,
        "CLOSE": close,
        "CONTRACTS": volume,
        "OPEN_INT": "100",
        "CHG_IN_OI": "0",
    }


def session(day: date, *, selectable: bool) -> dict:
    bars = [
        {"close": 15000.0 + i, "high": 15010.0 + i, "low": 14990.0 + i, "volume": 1000.0}
        for i in range(60)
    ]
    row = option_row(day, volume="1000" if selectable else "0",
                     high="100", low="90", close="95")
    next_row = option_row(day, volume="0", high="100", low="90", close="95")
    return {"date": day, "index": bars, "rows": [row], "next_rows": [next_row]}


class TestLabels(unittest.TestCase):
    def test_horizons_constant(self):
        self.assertEqual(labels.HORIZONS, (1, 3, 5))

    def test_last_session_without_next_rows_is_skipped(self):
        from fno import labels as label_module
        from fno import trading
        config = trading.load_trading()
        sessions = [{
            "date": date(2024, 1, 1), "index": [{"close": 100.0 + i, "high": 101.0 + i,
                "low": 99.0 + i, "volume": 1000.0} for i in range(60)],
            "rows": [], "next_rows": None,
        }]
        self.assertEqual(label_module.build_labels(
            sessions=sessions, conditions={"config_version": "v1"}, risk_inr=800.0,
            lot_timeline=[{"symbol": "NIFTY", "from": "2020-01-01", "lot": 25}],
            capital_inr=100000.0, half_spread=0.5, slippage=0.5, stop_pct=0.03,
            target_inr=float(trading.require(config, "execution.target_inr")),
        ), [])

    def test_build_labels_produces_the_declared_horizons_from_a_fixture(self):
        start = date(2024, 1, 1)
        sessions = [session(start + timedelta(days=i), selectable=i == 0) for i in range(7)]
        built = labels.build_labels(
            sessions=sessions,
            conditions={"config_version": "labels-test-v1"},
            risk_inr=100000.0,
            lot_timeline=[{"symbol": "NIFTY", "from": "2021-01-01", "lot": 25}],
            capital_inr=100000.0,
            half_spread=0.5,
            slippage=0.5,
            stop_pct=0.03,
            target_inr=400.0,
        )
        self.assertEqual(len(built), 1)
        self.assertEqual(built[0]["date"], start.isoformat())
        self.assertEqual(set(built[0]["labels"]), {"h1", "h3", "h5"})
        for horizon in labels.HORIZONS:
            label = built[0]["labels"][f"h{horizon}"]
            # The forward bar's low is below the 3% stop, so every horizon must
            # stop out first and settle a real (negative) net return.
            self.assertTrue(label["stop_first"], label)
            self.assertEqual(label["exit_reason"], "stop", label)
            self.assertIsInstance(label["net_return_inr"], float, label)
            self.assertLess(label["net_return_inr"], 0, label)


if __name__ == "__main__":
    unittest.main()
