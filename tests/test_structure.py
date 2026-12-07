"""Daily structure zones tests (idea donor: market-lab, MIT)."""

import unittest

from fno import structure


def bars(count=20, base=100.0):
    out = []
    for i in range(count):
        close = base + (i % 7) * 3  # oscillating, so the pivot test has real swings
        out.append({"date": f"2024-01-{i + 1:02d}", "open": close - 1,
                    "high": close + 2, "low": close - 3, "close": close})
    return out


class TestStructure(unittest.TestCase):
    def test_insufficient_bars_fail_closed(self):
        result = structure.analyse(bars(3))
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["zones"], [])

    def test_rising_bars_produce_candles_and_levels(self):
        result = structure.analyse(bars())
        self.assertEqual(result["state"], "ok")
        self.assertEqual(len(result["candles"]), 20)
        self.assertTrue(result["levels"])
        self.assertTrue(all(set(("open", "high", "low", "close")) <= set(c) for c in result["candles"]))

    def test_ignore_non_finite_bars(self):
        data = bars()
        data[5] = {"date": "bad", "open": float("nan"), "high": 1, "low": 1, "close": 1}
        result = structure.analyse(data)
        self.assertEqual(result["state"], "ok")
        self.assertEqual(len(result["candles"]), 19)


if __name__ == "__main__":
    unittest.main()
