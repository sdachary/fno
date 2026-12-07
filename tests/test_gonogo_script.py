"""Offline script test for the go/no-go runner."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from run_gonogo import main, permutation_p_value  # noqa: E402


class TestGoNoGoScript(unittest.TestCase):
    def test_fixture_run_is_blocked_not_fabricated(self):
        self.assertEqual(main(["--fixture"]), 2)

    def test_script_reads_the_fetched_archive_location(self):
        source = (ROOT / "scripts/run_gonogo.py").read_text()
        self.assertIn('cache.build(ROOT / "data/nse")', source)
        self.assertNotIn('cache.build(ROOT / "data")', source)

    def test_permutation_p_value_is_bounded(self):
        p = permutation_p_value([0.6, 0.4, 0.7, 0.3], [1, 0, 1, 0], draws=20)
        self.assertTrue(0.0 <= p <= 1.0)


if __name__ == "__main__":
    unittest.main()
