"""Documentation matches the shipped policy (KAN-209)."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestDocsMatchPolicy(unittest.TestCase):
    def test_no_stale_capital_risk_or_config_claims(self):
        stale = {
            "README.md": ["0.5 percent", "no default live total-loss rupee cap"],
            "AGENTS.md": ["20,000", "config/*.yaml", "GitHub Actions only"],
            "docs/GUARDRAILS.md": ["No live rupee cap is set"],
        }
        for name, needles in stale.items():
            text = (ROOT / name).read_text()
            for needle in needles:
                self.assertNotIn(needle, text, f"{name} still says {needle!r}")

    def test_current_policy_numbers_are_present(self):
        self.assertIn("0.85 percent", (ROOT / "README.md").read_text())
        self.assertIn("INR 30,000", (ROOT / "README.md").read_text())
        self.assertIn("1,00,000", (ROOT / "AGENTS.md").read_text())


if __name__ == "__main__":
    unittest.main()
