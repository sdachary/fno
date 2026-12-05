"""Tests for config/trading.toml as the only source of trading numbers (KAN-198)."""

import tempfile
import unittest
from pathlib import Path

from fno import contract, ledger, trading


class TestTradingConfig(unittest.TestCase):
    def test_shipped_config_resolves_every_consumed_key(self):
        cfg = trading.load_trading()
        for key in ("execution.target_inr", "execution.stop_pct", "execution.slippage_inr",
                    "execution.dte_min", "execution.dte_max", "charges.brokerage_per_order_inr",
                    "selector.min_net_inr", "selector.default_target_inr"):
            self.assertIsNotNone(trading.require(cfg, key), key)

    def test_missing_null_nan_and_unknown_sections_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "trading.toml"
            path.write_text('[execution]\ntarget_inr = 200\nabc = ""\n')
            cfg = trading.load_trading(path)
            with self.assertRaisesRegex(ValueError, "unconfigured: execution.stop_pct"):
                trading.require(cfg, "execution.stop_pct")
            with self.assertRaisesRegex(ValueError, "unconfigured: execution.abc"):
                trading.require(cfg, "execution.abc")
            with self.assertRaisesRegex(ValueError, "unconfigured: missing.key"):
                trading.require(cfg, "missing.key")

    def test_module_constants_come_from_config(self):
        cfg = trading.load_trading()
        self.assertEqual(ledger.BROKERAGE_PER_ORDER,
                         trading.require(cfg, "charges.brokerage_per_order_inr"))
        self.assertEqual(contract.DEFAULT_TARGET_INR,
                         trading.require(cfg, "selector.default_target_inr"))
        self.assertEqual(contract.MIN_NET_INR,
                         trading.require(cfg, "selector.min_net_inr"))


if __name__ == "__main__":
    unittest.main()
