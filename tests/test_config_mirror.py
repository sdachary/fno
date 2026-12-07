"""The Pages Function mirrors config values; drift must fail tests."""

import pathlib
import tomllib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestConfigMirror(unittest.TestCase):
    def test_mirrored_numbers_match_toml(self):
        js = (ROOT / "functions/lib/config.js").read_text()
        conditions = tomllib.loads((ROOT / "config/conditions.toml").read_text())
        trading = tomllib.loads((ROOT / "config/trading.toml").read_text())
        self.assertIn(f"macdWeight: {conditions['flux']['macd_weight']}", js)
        self.assertIn(f"bullish: {conditions['bias_thresholds']['bullish_momentum']}", js)
        self.assertIn(f"stopPct: {trading['execution']['stop_pct']}", js)
        self.assertIn(f"targetInr: {trading['execution']['target_inr']}", js)
        self.assertIn(f"lotFallback: {int(trading['execution']['lot_fallback_nifty'])}", js)


if __name__ == "__main__":
    unittest.main()
