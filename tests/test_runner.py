"""Offline tests for the candidate-to-engine runner adapter (G2)."""

import unittest
from unittest.mock import patch

from fno.runner import PARAMETER_KEYS, backtest_runner, fixture_runner
from fno.strategy import Strategy


class TestRunner(unittest.TestCase):
    def test_unknown_and_missing_config_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "unknown runner parameter: mystery"):
            backtest_runner(sessions=[], conditions={}, risk_inr=1, lot_timeline=[],
                            capital_inr=1, defaults={"mystery": 1})
        with self.assertRaisesRegex(ValueError, "unconfigured: stop_pct"):
            backtest_runner(sessions=[], conditions={}, risk_inr=1, lot_timeline=[],
                            capital_inr=1, defaults={"stop_pct": None})

    def test_candidate_can_only_override_engine_parameters(self):
        runner = backtest_runner(sessions=[], conditions={}, risk_inr=1, lot_timeline=[],
                                 capital_inr=1, defaults={"stop_pct": 0.03})
        with self.assertRaisesRegex(ValueError, "unknown runner parameter: bad_key"):
            runner(Strategy("s", ("rsi",), {"bad_key": 1}, "v1"))

    def test_runner_calls_the_shared_engine_with_merged_arguments(self):
        runner = backtest_runner(sessions=["s"], conditions={"c": 1}, risk_inr=5,
                                 lot_timeline=["l"], capital_inr=100,
                                 defaults={"stop_pct": 0.03, "target_inr": 200})
        fake = {"trades": [], "metrics": {"net_expectancy": 7.0}, "refusals": {}}
        with patch("fno.backtest.run_backtest", return_value=fake) as call:
            result = runner(Strategy("s", ("rsi",), {"target_inr": 300}, "v1"))
        self.assertEqual(result, {"net_expectancy": 7.0})
        kwargs = call.call_args.kwargs
        self.assertEqual(kwargs["stop_pct"], 0.03)
        self.assertEqual(kwargs["target_inr"], 300)
        self.assertEqual(kwargs["sessions"], ["s"])
        self.assertNotIn("bad_key", kwargs)
        self.assertIn("max_hold_sessions", PARAMETER_KEYS)

    def test_fixture_runner_is_deterministic_and_flags_weak_parameters(self):
        good = Strategy("s", ("rsi",), {"window": 1}, "v1")
        weak = Strategy("s2", ("rsi",), {"window": 0.5}, "v1")
        self.assertEqual(fixture_runner(good)["net_expectancy"], 10.0)
        self.assertEqual(fixture_runner(weak)["net_expectancy"], -5.0)
        self.assertEqual(fixture_runner(good), fixture_runner(good))


if __name__ == "__main__":
    unittest.main()
