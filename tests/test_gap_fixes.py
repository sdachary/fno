"""Regressions for sizing, breadth and contract lot size."""

import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from fno import contract, gates
from fno.backtest import nifty_call_candidates
from fno.datasources.nse_public_archive import normalise_rows

try:  # pandas is optional in the bare CI test job
    import compute_signals
except ImportError:
    compute_signals = None

CSV = (
    "TradDt,TckrSymb,FinInstrmTp,OptnTp,XpryDt,StrkPric,ClsPric,TtlTradgVol,NewBrdLotQty\n"
    "2026-12-29,NIFTY,IDO,CE,2027-01-05,26500,10.0,5000,65\n"
)


class TestFluxGate(unittest.TestCase):
    def test_strong_reading_satisfies_its_own_direction_only(self):
        gates.evaluate_or_raise({"flux_direction": "strong_bullish"},
                                {"flux_direction": "bullish"})
        for reading in ("neutral", "bearish", "strong_bearish"):
            with self.assertRaises(gates.NoTrade):
                gates.evaluate_or_raise({"flux_direction": reading},
                                        {"flux_direction": "bullish"})


class TestExchangeLot(unittest.TestCase):
    def test_published_lot_overrides_the_fallback(self):
        from datetime import date

        chain = nifty_call_candidates(normalise_rows(CSV), date(2026, 12, 29))
        chosen = contract.select_contract(
            chain, lot=25, risk_inr=850, slippage=0.5, target_inr=200,
            stop_pct=0.03, min_volume=1000,
        )
        self.assertEqual(chosen["lot"], 65)


@unittest.skipIf(compute_signals is None, "pandas not installed")
class TestEquityLane(unittest.TestCase):
    def test_loss_including_charges_stays_inside_the_risk_budget(self):
        trade = compute_signals.select_equity_trade(
            {"close": 500.0, "atr_pct": 0.004, "flux": {"direction": "bullish"}},
            compute_signals.MARKET_CONFIG["nse_equity"],
            capital=100000, risk_pct=0.0085,
        )
        self.assertIsNotNone(trade)
        self.assertLessEqual(trade["max_loss"], 850.0)
        self.assertAlmostEqual(trade["position_value"], trade["quantity"] * 500.0)

    def test_single_symbol_moves_are_not_reported_as_breadth(self):
        import pandas as pd

        closes = [100.0 + i for i in range(80)]
        frame = pd.DataFrame(
            {"open": closes, "high": closes, "low": closes, "close": closes,
             "volume": [1000.0] * 80},
            index=pd.date_range("2026-12-01", periods=80, freq="5min", tz="UTC"),
        )
        with (ROOT / "config/conditions.toml").open("rb") as fh:
            conditions = compute_signals.tomllib.load(fh)
        computed = compute_signals.compute_features_for_symbol(frame, "X", {}, conditions)
        self.assertIsNone(computed["breadth"])


if __name__ == "__main__":
    unittest.main()
