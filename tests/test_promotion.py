"""Promotion gate tests (gap G5)."""

import unittest

from fno import promotion


class TestPromotion(unittest.TestCase):
    def test_shipped_config_resolves(self):
        cfg = promotion.load_research()
        self.assertGreater(promotion.require(cfg, "promotion.alpha"), 0)

    def test_promotes_only_with_control_floor_and_significance(self):
        ok, reasons = promotion.evaluate_promotion(
            expectancy=120.0, random_expectancy=-10.0, p_value=0.001,
            n_candidates=10, min_expectancy_inr=0.0, alpha=0.05,
        )
        self.assertTrue(ok, reasons)
        self.assertEqual(reasons, [])

    def test_random_control_and_floor_bind(self):
        ok, reasons = promotion.evaluate_promotion(
            expectancy=20.0, random_expectancy=30.0, p_value=0.001,
            n_candidates=2, min_expectancy_inr=0.0, alpha=0.05,
        )
        self.assertFalse(ok)
        self.assertIn("does_not_beat_random_entry", reasons)
        ok, reasons = promotion.evaluate_promotion(
            expectancy=-1.0, random_expectancy=-5.0, p_value=0.001,
            n_candidates=2, min_expectancy_inr=0.0, alpha=0.05,
        )
        self.assertIn("below_policy_expectancy_floor", reasons)

    def test_multiplicity_penalizes_large_search(self):
        ok, reasons = promotion.evaluate_promotion(
            expectancy=100.0, random_expectancy=0.0, p_value=0.02,
            n_candidates=40, min_expectancy_inr=0.0, alpha=0.05,
        )
        self.assertFalse(ok)
        self.assertIn("fails_multiplicity_correction", reasons)

    def test_missing_measurements_fail_closed(self):
        ok, reasons = promotion.evaluate_promotion(
            expectancy=100.0, random_expectancy=None, p_value=None,
            n_candidates=1, min_expectancy_inr=0.0, alpha=0.05,
        )
        self.assertFalse(ok)
        self.assertTrue(any(r.startswith("unconfigured:") for r in reasons), reasons)


if __name__ == "__main__":
    unittest.main()
