"""Options lane: pure sizing math and fail-closed behaviour (offline)."""

import pathlib
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from compute_options_signals import (  # noqa: E402
    cboe_call_candidates,
    compute_options_signal,
    us_call_candidates,
    us_select,
)

DAY = date(2026, 12, 29)


def _exp(days_out: int) -> int:
    return int(datetime.combine(DAY + timedelta(days=days_out), datetime.min.time(),
                                tzinfo=timezone.utc).timestamp())


def _fixture_chain() -> dict:
    return {"options": [{"calls": [
        {"expiration": _exp(10), "strike": 700.0, "bid": 5.0, "ask": 5.5,
         "volume": 5000, "lastPrice": 5.2},
        {"expiration": _exp(10), "strike": 710.0, "bid": 0.0, "ask": 0.0, "volume": 0},
        {"expiration": _exp(60), "strike": 700.0, "bid": 20.0, "ask": 21.0, "volume": 9000},
    ], "puts": []}]}


class TestUsSizing(unittest.TestCase):
    def test_candidates_filter_illiquid_and_out_of_window(self):
        candidates = us_call_candidates(_fixture_chain(), DAY, 3, 21, 1000)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["strike"], 700.0)
        self.assertTrue(3 <= candidates[0]["dte"] <= 21)

    def test_sizing_keeps_max_loss_inside_the_risk_budget(self):
        candidates = us_call_candidates(_fixture_chain(), DAY, 3, 21, 1000)
        chosen = us_select(candidates, risk_usd=850.0, capital_usd=100_000.0, stop_pct=0.03)
        self.assertIsNotNone(chosen)
        self.assertGreaterEqual(chosen["lot"], 1)
        self.assertLessEqual(chosen["max_loss_inr"], 850.0)
        self.assertLess(chosen["stop_premium"], chosen["entry_fill"])
        self.assertLess(chosen["entry_fill"], chosen["target_premium"])
        self.assertGreater(chosen["net_target_inr"], 0)

    def test_unaffordable_and_empty_fail_closed(self):
        candidates = us_call_candidates(_fixture_chain(), DAY, 3, 21, 1000)
        self.assertIsNone(us_select(candidates, risk_usd=100.0, capital_usd=100_000.0, stop_pct=0.03))
        self.assertIsNone(us_select([], risk_usd=850.0, capital_usd=100_000.0, stop_pct=0.03))


class TestCboeSizing(unittest.TestCase):
    def _rows(self):
        return [
            {"expiry": DAY + timedelta(days=10), "strike": 700.0, "right": "CE",
             "bid": 5.0, "ask": 5.5, "volume": 5000, "open_interest": 9000, "last": 5.2},
            {"expiry": DAY + timedelta(days=10), "strike": 710.0, "right": "CE",
             "bid": 0.0, "ask": 0.0, "volume": 0, "open_interest": 0, "last": 0.0},
            {"expiry": DAY + timedelta(days=60), "strike": 700.0, "right": "CE",
             "bid": 20.0, "ask": 21.0, "volume": 9000, "open_interest": 9000, "last": 20.5},
            {"expiry": DAY + timedelta(days=10), "strike": 700.0, "right": "PE",
             "bid": 4.0, "ask": 4.5, "volume": 5000, "open_interest": 5000, "last": 4.2},
        ]

    def test_candidates_keep_only_liquid_in_window_calls(self):
        candidates = cboe_call_candidates(self._rows(), DAY, 3, 21, 1000)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["strike"], 700.0)
        self.assertEqual(candidates[0]["right"], "CE")

    def test_sizing_matches_the_yahoo_path(self):
        candidates = cboe_call_candidates(self._rows(), DAY, 3, 21, 1000)
        chosen = us_select(candidates, risk_usd=850.0, capital_usd=100_000.0, stop_pct=0.03)
        self.assertIsNotNone(chosen)
        self.assertLessEqual(chosen["max_loss_inr"], 850.0)
        self.assertGreater(chosen["net_target_inr"], 0)


class TestNseFailClosed(unittest.TestCase):
    def test_missing_chain_publishes_an_explicit_unavailable_card(self):
        with mock.patch("compute_options_signals.latest_archive_chain",
                        return_value=(None, None)):
            signal = compute_options_signal("nse_options", slot="plan")
        update = signal["days"][0]["updates"][0]
        self.assertTrue(update["published"])
        self.assertEqual(update["decision"], "no_trade")
        self.assertEqual(update["no_trade_reason"], "option_chain_unavailable")
        self.assertIsNone(update["contract"])
        self.assertEqual(signal["evidence"]["options_lane"]["paper_only"], True)

    def test_short_history_is_not_a_trade(self):
        record = {"status": "ok", "row_count": 10, "rows": []}
        with mock.patch("compute_options_signals.latest_archive_chain",
                        return_value=(DAY, record)), \
             mock.patch("compute_options_signals.fetch_daily_bars", return_value=[]):
            signal = compute_options_signal("nse_options", slot="plan")
        update = signal["days"][0]["updates"][0]
        self.assertEqual(update["no_trade_reason"], "insufficient_history")
        self.assertIsNone(update["contract"])


class TestSchema(unittest.TestCase):
    def test_options_schema_matches_the_equity_lane_shape(self):
        with mock.patch("compute_options_signals.latest_archive_chain",
                        return_value=(None, None)):
            signal = compute_options_signal("nse_options", slot="plan")
        for key in ("generated_at", "market", "kind", "instrument", "currency", "days", "evidence"):
            self.assertIn(key, signal)
        day = signal["days"][0]
        for key in ("date", "updates"):
            self.assertIn(key, day)
        update = day["updates"][0]
        for key in ("slot", "title", "published", "decision", "label", "contract",
                    "no_trade_reason", "gate", "reasons"):
            self.assertIn(key, update)


if __name__ == "__main__":
    unittest.main()
