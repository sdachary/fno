"""Swing Lab structure tests (idea donor: market-lab, MIT)."""

import unittest

from fno import swinglab


def sessions(count=6, close=100.0, low=95.0, high=110.0):
    out = []
    for i in range(count):
        bars = [{"close": close + i, "high": high + i, "low": low + i,
                 "open": close + i - 1, "volume": 1000.0} for _ in range(60)]
        out.append({"date": f"2024-01-{i + 1:02d}", "index": bars})
    return out


class TestSwingLab(unittest.TestCase):
    def test_only_declared_thresholds_produce_specs(self):
        self.assertEqual(swinglab.make_specs({}), [])
        specs = swinglab.make_specs({"trend": "up", "rsi_floor": 40, "rsi_cap": 68})
        self.assertEqual({s.name for s in specs}, {"trend_up", "rsi_band"})
        self.assertEqual(swinglab.load_specs(), [])

    def test_evaluate_reports_r_outcomes_mfe_and_hit_rate(self):
        spec = swinglab.SwingSpec("always", lambda f: (True, 95.0), {})
        report = swinglab.evaluate(spec, sessions(), exit_r=(1.0, 2.0))
        self.assertEqual(report["strategy"], "always")
        self.assertEqual(report["signals"], 5)
        self.assertEqual(set(report["by_exit"]), {"1.0", "2.0"})
        for entry in report["by_exit"].values():
            self.assertIsInstance(entry["expectancy_r"], float)
            self.assertIsInstance(entry["hit_rate_pct"], float)
        self.assertIsInstance(report["mfe_r"], float)

    def test_unusable_stop_is_skipped_not_guessed(self):
        spec = swinglab.SwingSpec("bad_stop", lambda f: (True, 999.0), {})
        report = swinglab.evaluate(spec, sessions())
        self.assertEqual(report["signals"], 0)
        self.assertIsNone(report["mfe_r"])


if __name__ == "__main__":
    unittest.main()
