"""Relative strength map tests (idea donor: market-lab, MIT)."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

from fno import nse, sector


QUOTES = [
    {"name": "NIFTY 50", "change_pct": 0.5},
    {"name": "NIFTY IT", "change_pct": 1.5},
    {"name": "NIFTY PHARMA", "change_pct": -0.5},
]


class TestSector(unittest.TestCase):
    def test_ranks_indices_against_the_benchmark(self):
        result = sector.relative_strength(QUOTES)
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["leaders"][0]["name"], "NIFTY IT")
        self.assertAlmostEqual(result["leaders"][0]["vs_benchmark_pct"], 1.0)
        self.assertEqual(result["laggards"][0]["name"], "NIFTY PHARMA")

    def test_missing_benchmark_fails_closed(self):
        result = sector.relative_strength([{"name": "NIFTY IT", "change_pct": 1.0}])
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["reason"], "missing_benchmark")
        self.assertEqual(result["rows"], [])

    def test_nse_index_csv_produces_the_quotes(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d)
            day = date(2026, 12, 7)
            (dest / f"ind_close_all_{day.day:02d}{day.month:02d}{day.year:04d}.csv").write_text(
                "Index Name,Index Date,Change(%)\n"
                "NIFTY 50,07-12-2026,0.5\n"
                "NIFTY IT,07-12-2026,1.5\n"
            )
            quotes = nse.read_index_quotes(dest, day)
            self.assertEqual(len(quotes), 2)
            self.assertEqual(sector.relative_strength(quotes)["leaders"][0]["name"], "NIFTY IT")


if __name__ == "__main__":
    unittest.main()
