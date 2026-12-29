"""The committed frontend stays self-contained and interactive."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestFrontend(unittest.TestCase):
    def test_no_external_assets_or_scripts(self):
        html = (ROOT / "web/index.html").read_text()
        self.assertNotIn("<script src=", html)
        self.assertNotIn("<link href=", html)
        self.assertNotIn("fonts.googleapis", html)
        self.assertNotIn("unpkg.com", html)

    def test_interactive_and_motion_hooks(self):
        html = (ROOT / "web/index.html").read_text()
        for marker in ("requestAnimationFrame", "pointermove", "@keyframes shimmer",
                       "prefers-reduced-motion", "/api/live", "<canvas",
                       "/api/signals?market=", "color-scheme", "aria-busy",
                       'role="status"', "prefers-color-scheme",
                       "AbortSignal.timeout", "Promise.allSettled",
                       "Not published yet", "Intraday paper lab",
                       "Feed unavailable", 'role="group"',
                       "Notional target", "Missing required inputs",
                       "theme-toggle", "price-map", "action-headline",
                       "Paper gate", "What the published state means",
                       "snapshotAgeHours", "snapshot stale",
                       "data-market=\"nse_equity\"", "data-market=\"us_equity\"", "data-market=\"nse_options\""):
            self.assertIn(marker, html)
        self.assertIn("transition:width .7s", html)
        self.assertNotIn(".innerHTML", html)
        self.assertNotIn("setInterval(", html)

    def test_null_numbers_cannot_be_rendered_as_zero(self):
        html = (ROOT / "web/index.html").read_text()
        self.assertIn("function finite(v)", html)
        for formatter in ("num(v", "signed(v", "rupees(v"):
            self.assertIn(formatter, html)
        self.assertIn("v===null||v===undefined", html)
        self.assertIn("v.trim()===''", html)

    def test_committed_db_snapshot_carries_the_evidence_block(self):
        import json
        data = json.loads((ROOT / "web/signals.json").read_text())
        evidence = data["evidence"]
        for key in ("trading_days", "closed_trades", "net_expectancy",
                    "discipline", "ledger", "model", "go_no_go"):
            self.assertIn(key, evidence)
        # The old snapshot has no closed trade: a number here would be invented.
        self.assertIsNone(evidence["net_expectancy"])
        self.assertEqual(evidence["ledger"]["trade_count"], 0)
        check = data["days"][0]["updates"][1]
        # A genuine chain decides (with a contract); missing inputs must fail
        # closed as NO_TRADE with no invented contract. The KAN-370 Oracle
        # snapshot honestly reports option_chain_unavailable for the post-close
        # plan, so accept that refusal while still forbidding fabricated trades.
        undecided = {"no_index_data", "insufficient_history",
                     "option_chain_unavailable", "option_chain_not_yet_published"}
        if check.get("no_trade_reason") in undecided:
            self.assertEqual(check.get("decision"), "no_trade")
            self.assertIsNone(check.get("contract"))
        elif check.get("no_trade_reason") is None:
            self.assertIsNotNone(check.get("contract"))
        else:
            self.assertNotIn("option_chain_unavailable", check.get("reasons", []))
        equity = data["equity_intraday"]
        self.assertEqual(equity["state"], "unavailable")
        self.assertEqual(equity["signals"], [])
        self.assertIsNone(equity["metrics"]["closed_trades"])
        self.assertIn("five_minute_stock_candles", equity["missing_fields"])
        self.assertFalse(evidence["equity_intraday"]["live_trading_enabled"])


if __name__ == "__main__":
    unittest.main()
