"""The Oracle seed is meaningful from a fresh CI checkout (KAN-195)."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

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


if __name__ == "__main__":
    unittest.main()
