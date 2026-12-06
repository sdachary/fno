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

    def test_no_active_fyers_artifacts_or_references(self):
        self.assertFalse((ROOT / "docs/FYERS-FACTS.md").exists())
        self.assertFalse((ROOT / "fno-daily.service").exists())
        self.assertFalse((ROOT / "fno-daily.timer").exists())
        active = [
            "AGENTS.md", "README.md", "docs/STATUS.md", "docs/PHASE-0.md",
            "docs/SELF-LEARNING-GAPS.md", "config/conditions.toml",
            "scripts/daily_job.py", "src/fno/gonogo.py",
            "src/fno/data/equity_fetcher.py",
        ]
        for name in active:
            text = (ROOT / name).read_text()
            self.assertNotIn("fyers", text.lower(), f"stale Fyers reference in {name}")

    def test_conditions_decision_is_recorded(self):
        agents = (ROOT / "AGENTS.md").read_text()
        conditions = (ROOT / "config/conditions.toml").read_text()
        self.assertIn("no rule-based personal entry conditions", agents)
        self.assertIn("deliberately has no gate", conditions)

    def test_current_policy_numbers_are_present(self):
        self.assertIn("0.85 percent", (ROOT / "README.md").read_text())
        self.assertIn("INR 30,000", (ROOT / "README.md").read_text())
        self.assertIn("1,00,000", (ROOT / "AGENTS.md").read_text())


if __name__ == "__main__":
    unittest.main()
