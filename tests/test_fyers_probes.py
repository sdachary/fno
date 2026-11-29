"""Tests for the three Fyers probes (offline, with fake transport)."""

import unittest
from unittest.mock import MagicMock

from fno import fyers


class TestProbes(unittest.TestCase):
    """Test the probe logic with a fake transport."""

    def setUp(self):
        self.client_id = "TEST-100"
        self.access_token = "TEST_ACCESS_TOKEN"
        self.fake_transport = MagicMock()

    def _make_client(self):
        return fyers.FyersClient(
            client_id=self.client_id,
            access_token=self.access_token,
            transport=self.fake_transport,
        )

    def _mock_response(self, status: int, payload: dict):
        """Configure the fake transport to return a response."""
        import json
        self.fake_transport.reset_mock()
        self.fake_transport.return_value = (status, json.dumps(payload))

    def test_probe_1_intraday_reach_75_bars(self):
        """Probe 1: intraday 5-min returns 75 bars for a date in range."""
        client = self._make_client()

        # Mock 75 candles
        candles = [[i, 100, 101, 99, 100, 1000] for i in range(75)]
        self._mock_response(200, {"s": "ok", "candles": candles})

        payload = client.history(
            symbol=fyers.NIFTY,
            resolution="5",
            range_from="2025-11-03",
            range_to="2025-11-03",
        )
        result = fyers.candle_rows(payload)
        self.assertEqual(len(result), 75)

    def test_probe_1_intraday_refused_outside_window(self):
        """Probe 1: intraday refused with -50 for date outside 1-year window."""
        client = self._make_client()

        self._mock_response(422, {"s": "error", "code": -50, "message": "Invalid input"})

        with self.assertRaises(fyers.FyersError) as cm:
            client.history(
                symbol=fyers.NIFTY,
                resolution="5",
                range_from="2025-10-31",
                range_to="2025-10-31",
            )
        self.assertEqual(cm.exception.code, -50)

    def test_probe_2_expired_fo_flow(self):
        """Probe 2: expiry_dates -> underlying_symbols -> fno_history."""
        client = self._make_client()

        # Step 1: expiry_dates
        self._mock_response(200, {
            "s": "ok",
            "data": {
                "expiry_dates": {
                    "options": ["2024-11-28", "2024-11-21"],
                    "futures": ["2024-11-28"]
                }
            }
        })
        payload = client.expiry_dates(symbol=fyers.NIFTY, range_from="2024-11-01", range_to="2024-11-30")
        expiries = payload["data"]["expiry_dates"]["options"]
        self.assertEqual(len(expiries), 2)
        self.assertIn("2024-11-28", expiries)

        # Step 2: underlying_symbols
        self._mock_response(200, {
            "s": "ok",
            "data": {
                "underlying_symbols": [
                    "NSE:NIFTY24NOV22500CE",
                    "NSE:NIFTY24NOV22600CE",
                    "NSE:NIFTY24NOV22500PE"
                ]
            }
        })
        payload = client.underlying_symbols(symbol=fyers.NIFTY, expiry_date="2024-11-28")
        symbols = payload["data"]["underlying_symbols"]
        self.assertEqual(len(symbols), 3)
        ce_contract = next(s for s in symbols if "CE" in s)

        # Step 3: fno_history for the contract
        self._mock_response(200, {
            "s": "ok",
            "candles": [
                [1732147200, 22500, 22600, 22400, 22550, 100, 50, 0.15, 0.5, 0.02, -0.1, 0.05],
                [1732233600, 22550, 22650, 22500, 22600, 120, 60, 0.16, 0.5, 0.02, -0.1, 0.05],
            ]
        })
        payload = client.fno_history(
            symbol=ce_contract,
            resolution="D",
            range_from="2024-11-21",
            range_to="2024-11-28",
        )
        candles = fyers.candle_rows(payload)
        self.assertEqual(len(candles), 2)
        # Check row shape: [epoch, o, h, l, c, oi, volume, iv, delta, gamma, theta, vega]
        self.assertEqual(len(candles[0]), 12)

    def test_probe_3_option_chain_shape(self):
        """Probe 3: live option chain has all required fields and greeks."""
        client = self._make_client()

        self._mock_response(200, {
            "s": "ok",
            "data": {
                "callOi": 100000,
                "putOi": 95000,
                "expiryData": {"date": "28 Nov 2024", "expiry": 1732838400, "expiry_flag": "W"},
                "indiavixData": {"value": 14.5},
                "options": [{
                    "ask": 150.5,
                    "bid": 149.5,
                    "ltp": 150.0,
                    "ltpch": 2.5,
                    "ltpchp": 1.69,
                    "oi": 50000,
                    "oich": 1000,
                    "oichp": 2.0,
                    "prev_oi": 49000,
                    "volume": 25000,
                    "strike_price": 22500,
                    "option_type": "CE",
                    "symbol": "NSE:NIFTY24NOV22500CE",
                    "fyToken": 12345,
                    "greeks": {
                        "delta": 0.52,
                        "gamma": 0.0015,
                        "theta": -0.85,
                        "vega": 12.3,
                        "iv": 0.158
                    }
                }]
            }
        })

        payload = client.option_chain(symbol=fyers.NIFTY, strikecount=15, greeks=1)

        data = payload["data"]
        # Envelope fields
        self.assertIn("callOi", data)
        self.assertIn("putOi", data)
        self.assertIn("expiryData", data)
        self.assertIn("indiavixData", data)
        self.assertEqual(data["expiryData"]["expiry_flag"], "W")

        # Options data
        options = data["options"]
        self.assertEqual(len(options), 1)
        opt = options[0]

        required = ["ask", "bid", "ltp", "ltpch", "ltpchp", "oi", "oich", "oichp",
                    "prev_oi", "volume", "strike_price", "option_type", "symbol",
                    "fyToken", "greeks"]
        for field in required:
            self.assertIn(field, opt, f"Missing field: {field}")

        # Greeks
        greeks = opt["greeks"]
        for g in ["delta", "gamma", "theta", "vega", "iv"]:
            self.assertIn(g, greeks, f"Missing greek: {g}")


if __name__ == "__main__":
    unittest.main()