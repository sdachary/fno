"""Offline tests for the validation-before-deployment gate (KAN-141)."""

import json
import tempfile
import unittest
from pathlib import Path

from fno.validation import check_syntax, load_book, validate_before_deployment

REPO = Path(__file__).resolve().parents[1]


class TestValidationBeforeDeployment(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.root.mkdir(exist_ok=True)
        (self.root / "config").mkdir()
        (self.root / "src").mkdir()
        (self.root / "scripts").mkdir()
        self.policy = self.root / "config" / "policy.toml"
        self.policy.write_bytes((REPO / "config" / "policy.toml").read_bytes())
        (self.root / "config" / "conditions.toml").write_text(
            'config_version = "validation-test-v1"\n'
        )
        self.book = self.root / "book.jsonl"
        self.write_book(60, 10.0)

    def write_book(self, days, pnl):
        with self.book.open("w") as f:
            for i in range(days):
                f.write(json.dumps({
                    "date": f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}",
                    "provenance": "system", "suggestion": "TAKE", "action": "TAKE",
                    "config_version": "validation-test-v1",
                    "net_pnl_inr": pnl,
                }) + "\n")

    def test_valid_paper_evidence_and_compiling_modules_pass(self):
        ok, reasons = validate_before_deployment(self.policy, self.book, self.root)
        self.assertTrue(ok, reasons)
        self.assertEqual(reasons, [])

    def test_insufficient_evidence_blocks(self):
        self.write_book(3, 10.0)
        ok, reasons = validate_before_deployment(self.policy, self.book, self.root)
        self.assertFalse(ok)
        self.assertTrue(any("trading days" in r for r in reasons), reasons)
        self.assertTrue(any("closed trades" in r for r in reasons), reasons)

    def test_non_positive_expectancy_blocks(self):
        self.write_book(60, -1.0)
        ok, reasons = validate_before_deployment(self.policy, self.book, self.root)
        self.assertFalse(ok)
        self.assertTrue(any("net expectancy" in r for r in reasons), reasons)

    def test_live_flag_blocks_and_no_flag_is_written(self):
        self.policy.write_text(self.policy.read_text().replace("live_trading = false",
                                                               "live_trading = true"))
        ok, reasons = validate_before_deployment(self.policy, self.book, self.root)
        self.assertFalse(ok)
        self.assertTrue(any("live_trading" in r for r in reasons), reasons)
        self.assertNotIn("live_trading = true", (REPO / "config" / "policy.toml").read_text())

    def test_book_from_another_config_version_blocks(self):
        with self.book.open("w") as f:
            for i in range(60):
                f.write(json.dumps({
                    "date": f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}",
                    "provenance": "system", "suggestion": "TAKE", "action": "TAKE",
                    "config_version": "phase2-starter-v1", "net_pnl_inr": 10.0,
                }) + "\n")
        ok, reasons = validate_before_deployment(self.policy, self.book, self.root)
        self.assertFalse(ok)
        self.assertTrue(any("config_version mismatch" in r for r in reasons), reasons)

    def test_unpromoted_candidate_blocks_deployment(self):
        ok, reasons = validate_before_deployment(
            self.policy, self.book, self.root,
            promotion_results=[{"strategy_id": "s1", "promoted": False,
                                "reasons": ["does_not_beat_random_entry"]}],
        )
        self.assertFalse(ok)
        self.assertTrue(any("promotion blocked for s1" in r for r in reasons), reasons)

    def test_syntax_error_blocks(self):
        (self.root / "scripts" / "broken.py").write_text("def broken(:\n")
        self.assertTrue(any("syntax error" in r for r in check_syntax(self.root)))
        ok, reasons = validate_before_deployment(self.policy, self.book, self.root)
        self.assertFalse(ok)
        self.assertTrue(any("syntax error" in r for r in reasons), reasons)

    def test_missing_book_and_missing_policy_fail_closed(self):
        self.book.unlink()
        ok, reasons = validate_before_deployment(self.policy, self.book, self.root)
        self.assertFalse(ok)
        self.assertTrue(any("unconfigured: book" in r for r in reasons), reasons)
        with self.assertRaises(FileNotFoundError):
            load_book(self.book)
        ok, reasons = validate_before_deployment(self.root / "none.toml", self.book, self.root)
        self.assertFalse(ok)
        self.assertTrue(any("unconfigured: policy" in r for r in reasons), reasons)


if __name__ == "__main__":
    unittest.main()
