"""Offline baseline model tests (Phase 4 go/no-go)."""

import unittest

from fno import baseline


def vector(value):
    return [value, 50.0, 1.0, 0.5, 1.0, 1.0, 10.0, 0.5, 1.0, 10.0]


class TestBaseline(unittest.TestCase):
    def test_vectorize_uses_fixed_width_and_rejects_missing_required(self):
        features = {"trend": "up", "rsi": 60.0, "macd": 2.0, "macd_signal": 1.0,
                    "atr_pct": 1.0, "volume_ratio": 1.2, "dte": 8}
        result = baseline.vectorize(features)
        self.assertEqual(len(result), len(baseline.FEATURES))
        self.assertEqual(result[0], 1.0)
        self.assertTrue(result[7:])  # optional flags default to zero-valued slots
        self.assertIsNone(baseline.vectorize({**features, "rsi": None}))
        self.assertEqual(baseline.vectorize({**features, "trend": "sideways"})[0], 0.0)
        self.assertIsNone(baseline.vectorize({**features, "trend": "unknown"}))

    def test_fit_predict_produces_probabilities_in_range(self):
        vectors = [vector(0.0)] * 20 + [vector(2.0)] * 20
        outcomes = [0] * 20 + [1] * 20
        model = baseline.LogisticBaseline.fit(vectors, outcomes)
        predictions = [model.predict(v) for v in vectors]
        self.assertTrue(all(0.0 <= p <= 1.0 for p in predictions))
        self.assertGreater(predictions[-1], predictions[0])

    def test_fit_rejects_mismatched_data(self):
        with self.assertRaisesRegex(ValueError, "unconfigured: training data"):
            baseline.LogisticBaseline.fit([], [])


if __name__ == "__main__":
    unittest.main()
