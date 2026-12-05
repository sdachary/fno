"""Tests for the Phase 4 go/no-go evaluation."""

import unittest
from fno import gonogo


class TestGoNoGo(unittest.TestCase):
    """Test the go/no-go evaluation."""

    def test_compute_brier_score_perfect(self):
        """Perfect predictions give Brier score of 0."""
        predictions = [1.0, 0.0, 1.0, 0.0]
        outcomes = [1, 0, 1, 0]
        brier = gonogo.compute_brier_score(predictions, outcomes)
        self.assertEqual(brier, 0.0)

    def test_compute_brier_score_random(self):
        """Random coin flip (0.5) gives Brier score of 0.25."""
        predictions = [0.5, 0.5, 0.5, 0.5]
        outcomes = [1, 0, 1, 0]
        brier = gonogo.compute_brier_score(predictions, outcomes)
        self.assertEqual(brier, 0.25)

    def test_compute_brier_score_worst(self):
        """Perfectly wrong predictions give Brier score of 1."""
        predictions = [0.0, 1.0, 0.0, 1.0]
        outcomes = [1, 0, 1, 0]
        brier = gonogo.compute_brier_score(predictions, outcomes)
        self.assertEqual(brier, 1.0)

    def test_compute_reliability_curve(self):
        """Reliability curve bins predictions correctly."""
        predictions = [0.1, 0.2, 0.8, 0.9]
        outcomes = [0, 0, 1, 1]
        reliability = gonogo.compute_reliability_curve(predictions, outcomes, n_bins=10)
        # With 10 bins, predictions fall into bins 1, 2, 8, 9
        self.assertEqual(len(reliability), 4)
        # Check bins are ordered
        self.assertLess(reliability[0]["bin_center"], reliability[-1]["bin_center"])
        # Low predictions should have low observed frequency
        self.assertEqual(reliability[0]["obs_frequency"], 0.0)
        self.assertEqual(reliability[1]["obs_frequency"], 0.0)
        # High predictions should have high observed frequency
        self.assertEqual(reliability[2]["obs_frequency"], 1.0)
        self.assertEqual(reliability[3]["obs_frequency"], 1.0)

    def test_evaluate_go_no_go_insufficient_labels(self):
        """Go/no-go fails with insufficient labels."""
        label_set = [{"labels": {}}] * 10  # only 10 labels
        result = gonogo.evaluate_go_no_go(label_set, min_labels=50)
        self.assertFalse(result.should_proceed)
        self.assertIn("Insufficient labels", result.reason)

    def test_evaluate_go_no_go_no_valid_outcomes(self):
        """Go/no-go fails when no labels have outcomes."""
        label_set = [{
            "labels": {"h1": {"stop_first": True, "net_return_inr": None}}
        }] * 100
        result = gonogo.evaluate_go_no_go(label_set)
        self.assertFalse(result.should_proceed)
        self.assertIn("No valid labels with outcomes", result.reason)

    def test_evaluate_go_no_go_beats_random(self):
        """Go/no-go passes only when real predictions beat the base-rate control."""
        label_set = []
        predictions = []
        for i in range(100):
            pnl = 100.0 if i % 2 == 0 else -100.0
            label_set.append({"labels": {"h1": {"stop_first": i % 2 == 1,
                                                "net_return_inr": pnl,
                                                "exit_reason": "target"}}})
            predictions.append(0.9 if pnl > 0 else 0.1)
        result = gonogo.evaluate_go_no_go(label_set, brier_threshold=0.25,
                                          min_labels=50, predictions=predictions)
        self.assertTrue(result.should_proceed, result.reason)
        self.assertLess(result.brier_score, result.random_entry_brier)

    def test_missing_predictions_fail_closed(self):
        """No model output means no go/no-go — never a pinned 0.5 placeholder."""
        label_set = [{"labels": {"h1": {"stop_first": False,
                                        "net_return_inr": 100.0}}} for _ in range(60)]
        result = gonogo.evaluate_go_no_go(label_set)
        self.assertFalse(result.should_proceed)
        self.assertIn("unconfigured: predictions", result.reason)
        result = gonogo.evaluate_go_no_go(label_set, predictions=[0.5] * 59)
        self.assertFalse(result.should_proceed)
        self.assertIn("do not match", result.reason)


if __name__ == "__main__":
    unittest.main()