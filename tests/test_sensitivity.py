"""Offline tests for parameter-sensitivity weakness detection (KAN-142)."""

import json
import tempfile
import unittest
from pathlib import Path

from fno.sensitivity import detect_weakness, load_weakness, record_weakness, variants


class TestParameterSensitivity(unittest.TestCase):
    def test_variants_perturb_one_numeric_parameter_at_a_time(self):
        result = variants({"window": 10, "label": "x", "on": True}, (0.5, 2.0))
        self.assertEqual(set(result), {"windowx0.5", "windowx2.0"})
        self.assertEqual(result["windowx0.5"], {"window": 5.0, "label": "x", "on": True})
        self.assertEqual(result["windowx2.0"], {"window": 20.0, "label": "x", "on": True})

    def test_invalid_parameters_and_factors_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "unconfigured: parameters"):
            variants("not-a-dict")
        for bad in (0, 1, -2, True, "2"):
            with self.assertRaisesRegex(ValueError, "unconfigured: factor"):
                variants({"window": 10}, (bad,))

    def test_sign_flip_is_a_weakness_but_stable_edge_is_not(self):
        min_edge = 0.0
        weak = detect_weakness("s1", {"net_expectancy": 10.0},
                               {"windowx2.0": {"net_expectancy": -3.0}}, min_edge)
        self.assertEqual([f["reason"] for f in weak], ["sign_flip"])
        self.assertEqual(weak[0]["variant"], "windowx2.0")
        self.assertEqual(detect_weakness("s1", {"net_expectancy": 10.0},
                                         {"windowx2.0": {"net_expectancy": 5.0}}, min_edge), [])

    def test_missing_metric_and_no_edge_are_fail_closed_findings(self):
        self.assertEqual([f["reason"] for f in detect_weakness(
            "s1", {"net_expectancy": None}, {}, 0.0)], ["no_edge"])
        self.assertEqual([f["reason"] for f in detect_weakness(
            "s1", {"net_expectancy": -1.0}, {}, 0.0)], ["no_edge"])
        self.assertEqual([f["reason"] for f in detect_weakness(
            "s1", {"net_expectancy": 2.0}, {"v": {}}, 0.0)], ["missing_metric"])

    def test_findings_append_without_rewriting_and_stay_paper_only(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "weakness.jsonl"
            record_weakness([{"strategy_id": "s1", "reason": "sign_flip", "variant": "v",
                              "detail": "10 -> -3"}], path)
            first = path.read_bytes()
            record_weakness([{"strategy_id": "s2", "reason": "no_edge", "variant": "baseline",
                              "detail": "none"}], path)
            self.assertEqual(path.read_bytes().splitlines()[0], first.strip())
            rows = load_weakness(path)
            self.assertEqual([r["strategy_id"] for r in rows], ["s1", "s2"])
            for row in rows:
                self.assertNotIn("order", json.dumps(row))
                self.assertNotIn("live_trading", row)


if __name__ == "__main__":
    unittest.main()
