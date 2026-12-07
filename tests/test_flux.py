"""Visual flux readout tests (market status, not a trading gate)."""

import tomllib
import unittest
from pathlib import Path

from fno import flux, gates
from fno.panel import divergence_panel, render_flux_page
from fno.panel import ledger_card, model_comparison


CONDITIONS = {
    "flux": {"macd_weight": 0.2, "rsi_weight": 0.2,
             "breadth_weight": 0.2, "volume_weight": 0.3},
    "bias_thresholds": {"strong_bullish_momentum": 0.7, "bullish_momentum": 0.3,
                        "bearish_momentum": -0.3, "strong_bearish_momentum": -0.7},
}


class TestFlux(unittest.TestCase):
    def test_bullish_inputs_give_a_bullish_direction(self):
        reading = flux.compute_flux({
            "trend": "up", "rsi": 70.0, "macd": 12.0, "macd_signal": 5.0,
            "breadth": 0.8, "volume_ratio": 1.4,
        }, CONDITIONS)
        self.assertEqual(reading["direction"], "bullish")
        self.assertGreater(reading["momentum_score"], 0.3)
        self.assertEqual(reading["trend"], "up")
        self.assertTrue(reading["flow_known"])

    def test_bearish_inputs_give_a_bearish_direction(self):
        reading = flux.compute_flux({
            "trend": "down", "rsi": 30.0, "macd": 2.0, "macd_signal": 9.0,
            "breadth": 0.2, "volume_ratio": 0.7,
        }, CONDITIONS)
        self.assertEqual(reading["direction"], "bearish")
        self.assertLess(reading["momentum_score"], -0.3)

    def test_missing_flow_inputs_are_reported_not_fabricated(self):
        reading = flux.compute_flux({"trend": "up"}, CONDITIONS)
        self.assertFalse(reading["flow_known"])
        self.assertIsNone(reading["breadth"])
        self.assertIn(reading["direction"], ("bullish", "neutral"))

    def test_missing_config_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "unconfigured: flux.macd_weight"):
            flux.compute_flux({}, {"flux": {}, "bias_thresholds": {}})

    def test_shipped_config_gate_accepts_bullish_flux(self):
        root = Path(__file__).resolve().parents[1]
        with (root / "config/conditions.toml").open("rb") as f:
            conditions = tomllib.load(f)
        readings = {"trend": "up", "rsi": 70.0, "macd": 12.0, "macd_signal": 5.0,
                    "atr_pct": 1.0, "volume_ratio": 1.2, "dte": 8,
                    "breadth": 0.8, "flux_direction": "bullish"}
        gates.evaluate_or_raise(readings, conditions)
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise({**readings, "flux_direction": "bearish"}, conditions)
        self.assertEqual(ctx.exception.reason, "flux_direction")

    def test_page_renders_the_money_flow_readout(self):
        signals = {"days": [{"date": "2026-12-06", "updates": [{
            "slot": "12:00", "slot_time": "12:00", "decision": "no_trade",
            "label": "No trade", "basis": "Flux readout", "indicators": [],
            "gate": [], "contract": None,
            "flux": {"trend": "up", "direction": "bullish",
                     "momentum_score": 0.51, "breadth": 0.75,
                     "volume_ratio": 1.2, "flow_known": True},
        }]}]}
        html = render_flux_page(
            {"panel": divergence_panel([], max_added_rate_pct=5.0),
             "contract": {"state": "no_trade"},
             "ledger": ledger_card([]), "model": model_comparison(None)},
            signals, {"capital": {"paper_capital_inr": 100000}, "live": {}},
        )
        self.assertIn("Money flow: bullish", html)
        self.assertIn("Momentum +0.51", html)
        self.assertIn("flow-bar", html)
        self.assertIn("setInterval", html)
        self.assertIn("signals.json?ts=", html)
        self.assertIn("textContent", html)


    def test_page_renders_relative_strength_chips(self):
        signals = {"days": [{"date": "2026-12-06", "updates": []}],
                   "sector": {"state": "ok", "benchmark": "NIFTY 50",
                              "leaders": [{"name": "NIFTY IT", "vs_benchmark_pct": 1.2}],
                              "laggards": [{"name": "NIFTY PHARMA", "vs_benchmark_pct": -0.8}]}}
        html = render_flux_page(
            {"panel": divergence_panel([], max_added_rate_pct=5.0),
             "contract": {}, "ledger": ledger_card([]), "model": model_comparison(None)},
            signals, {"capital": {"paper_capital_inr": 100000}, "live": {}},
        )
        self.assertIn("Relative strength vs NIFTY 50", html)
        self.assertIn("NIFTY IT +1.20%", html)
        self.assertIn("sector-chip down", html)


    def test_visual_upgrades_render(self):
        signals = {
            "sparkline": [{"date": "2026-12-01", "close": 24000.0},
                          {"date": "2026-12-02", "close": 24100.0}],
            "days": [{"date": "2026-12-06", "updates": [
                {"slot": "09:00", "published": False},
                {"slot": "12:00", "published": True,
                 "flux": {"direction": "bullish", "momentum_score": 0.5,
                          "breadth": 0.7, "trend": "up", "flow_known": True}},
            ]}],
        }
        html = render_flux_page(
            {"panel": divergence_panel([], max_added_rate_pct=5.0),
             "contract": {}, "ledger": ledger_card([]), "model": model_comparison(None)},
            signals, {"capital": {"paper_capital_inr": 100000}, "live": {}},
        )
        self.assertIn('<polyline points=', html)
        self.assertIn('Not published yet', html)
        self.assertIn('class="update-card missing"', html)
        self.assertIn('class="dial"', html)
        self.assertIn('stroke-dasharray=', html)
        self.assertIn("/api/live", html)
        self.assertIn("applyLive", html)

    def test_live_cash_market_snapshot_renders(self):
        signals = {"days": [{"date": "2026-12-06", "updates": []}],
                   "live": {"state": "ok", "timestamp": "07-Dec-2026 15:40:00",
                            "nifty": {"last": 25921.2, "percChange": 0.87},
                            "breadth": {"rose": 110, "fell": 11},
                            "sector_indices": [{"indexName": "NIFTY IT", "percChange": 4.6}]}}
        html = render_flux_page(
            {"panel": divergence_panel([], max_added_rate_pct=5.0),
             "contract": {}, "ledger": ledger_card([]), "model": model_comparison(None)},
            signals, {"capital": {"paper_capital_inr": 100000}, "live": {}},
        )
        self.assertIn("Live cash market", html)
        self.assertIn("Nifty 25921.20", html)
        self.assertIn("NIFTY IT +4.60%", html)

    def test_daily_candlestick_chart_renders(self):
        reading = {"state": "ok",
                   "candles": [{"date": "2026-12-01", "open": 100.0, "high": 103.0,
                                "low": 99.0, "close": 102.0},
                               {"date": "2026-12-02", "open": 102.0, "high": 104.0,
                                "low": 100.0, "close": 101.0}],
                   "levels": [{"kind": "high", "price": 103.0}],
                   "zones": [{"kind": "bullish", "low": 99.0, "high": 100.0}]}
        signals = {"days": [{"date": "2026-12-06", "updates": []}], "structure": reading}
        html = render_flux_page(
            {"panel": divergence_panel([], max_added_rate_pct=5.0),
             "contract": {}, "ledger": ledger_card([]), "model": model_comparison(None)},
            signals, {"capital": {"paper_capital_inr": 100000}, "live": {}},
        )
        self.assertIn("candle-chart", html)
        self.assertIn("stroke-dasharray=\"4 4\"", html)
        self.assertIn("live structure zone", html)

    def test_sector_chips_carry_heat_weight(self):
        signals = {"days": [{"date": "2026-12-06", "updates": []}],
                   "sector": {"state": "ok", "benchmark": "NIFTY 50",
                              "leaders": [{"name": "NIFTY IT", "vs_benchmark_pct": 1.5}],
                              "laggards": []}}
        html = render_flux_page(
            {"panel": divergence_panel([], max_added_rate_pct=5.0),
             "contract": {}, "ledger": ledger_card([]), "model": model_comparison(None)},
            signals, {"capital": {"paper_capital_inr": 100000}, "live": {}},
        )
        self.assertIn("--heat:0.75", html)


if __name__ == "__main__":
    unittest.main()
