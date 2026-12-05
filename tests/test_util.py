"""Tests for finite-only numeric guards (KAN-190)."""

import math
import unittest

from fno import contract, features, sensitivity
from fno.util import finite, finite_eq, finite_ge, finite_gt, finite_le, finite_lt


class TestFiniteHelpers(unittest.TestCase):
    def test_finite_rejects_non_numbers_non_finite_and_bool(self):
        for bad in (math.nan, math.inf, -math.inf, "1", None, True, False):
            self.assertFalse(finite(bad), bad)
        for good in (0, 1, -1, 0.5, 1e9):
            self.assertTrue(finite(good), good)

    def test_all_comparisons_fail_on_nan(self):
        nan = math.nan
        self.assertFalse(finite_lt(nan, 1))
        self.assertFalse(finite_le(nan, 1))
        self.assertFalse(finite_gt(1, nan))
        self.assertFalse(finite_ge(1, nan))
        self.assertFalse(finite_eq(nan, nan))
        self.assertTrue(finite_lt(0, 1))
        self.assertTrue(finite_ge(1, 1))


class TestNaNGuardsInCallers(unittest.TestCase):
    def test_contract_rejects_nan_pct_and_risk(self):
        with self.assertRaises(ValueError):
            contract._check_pct("stop_pct", math.nan)
        with self.assertRaises(ValueError):
            contract._check_pct("stop_pct", math.inf)
        with self.assertRaises(ValueError):
            contract._check_pct("stop_pct", True)

    def test_sensitivity_skips_nan_parameters_and_rejects_nan_factors(self):
        result = sensitivity.variants({"window": math.nan, "good": 10}, (0.5,))
        self.assertNotIn("windowx0.5", result)
        self.assertIn("goodx0.5", result)
        with self.assertRaisesRegex(ValueError, "unconfigured: factor"):
            sensitivity.variants({"w": 10}, (math.nan,))

    def test_features_skip_non_finite_oi_and_changes(self):
        rows = [
            {"right": "CE", "open_int": math.nan, "chg_in_oi": math.nan, "close": 1},
            {"right": "CE", "open_int": 100, "chg_in_oi": math.inf, "close": 1},
            {"right": "PE", "open_int": 50, "chg_in_oi": 10, "close": 1},
        ]
        self.assertEqual(features.put_call_ratio(rows), 0.5)
        self.assertEqual(features.oi_change(rows), 10.0)


if __name__ == "__main__":
    unittest.main()
