"""The Oracle seed is meaningful from a fresh CI checkout (KAN-195)."""

import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import seed_oracle
from seed_oracle import FIXTURES, _source


class TestSeedFixtures(unittest.TestCase):
    def test_fixtures_exist_for_every_source(self):
        for name in ("book.jsonl", "manifest.jsonl", "index_manifest.jsonl",
                     "backtest_sessions.pkl"):
            self.assertTrue((FIXTURES / name).exists(), name)

    def test_missing_data_files_fall_back_to_committed_fixtures(self):
        root = FIXTURES.parent
        self.assertEqual(
            _source(root / "data/paper/book.jsonl", "book.jsonl"),
            FIXTURES / "book.jsonl",
        )
        self.assertEqual(
            _source(FIXTURES / "book.jsonl", "book.jsonl"),
            FIXTURES / "book.jsonl",
        )


class SeedNeverShrinksTheCache(unittest.TestCase):
    def test_empty_fetch_does_not_write_the_fixture_over_real_history(self):
        existing = [{"date": f"2021-01-{i % 28 + 1:02d}", "close": i} for i in range(1468)]
        conn = object()
        with patch.object(seed_oracle.oracle, "load_index_cache", return_value=existing), \
             patch.object(seed_oracle.oracle, "put_index_cache") as put:
            result = seed_oracle.merge_index_cache(conn, [])
        put.assert_not_called()
        self.assertEqual(result, existing)

    def test_new_sessions_are_merged_and_stored(self):
        existing = [{"date": "2021-01-01", "close": 1.0}]
        conn = object()
        with patch.object(seed_oracle.oracle, "load_index_cache", return_value=existing), \
             patch.object(seed_oracle.oracle, "put_index_cache") as put:
            result = seed_oracle.merge_index_cache(
                conn, [{"date": "2021-01-01", "close": 2.0}, {"date": "2021-01-02", "close": 3.0}])
        put.assert_called_once()
        self.assertEqual([r["close"] for r in put.call_args.args[3]], [2.0, 3.0])
        self.assertEqual(result, put.call_args.args[3])


if __name__ == "__main__":
    unittest.main()
