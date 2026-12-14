"""Offline tests for the NSE cm-market MCP client."""

import io
import json
import unittest
from unittest.mock import patch

from fno import livemcp


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    headers = {"Content-Type": "application/json"}


def tool_payload(value):
    return json.dumps({"result": {"content": [{"type": "text", "text": json.dumps(value)}]}}).encode()


class TestLiveMCP(unittest.TestCase):
    def test_call_tool_decodes_json_text(self):
        response = FakeResponse(tool_payload({"ok": True}))
        with patch.object(livemcp.urllib.request, "urlopen", return_value=response):
            self.assertEqual(livemcp.call_tool("cm_get_index_quote", {"indexName": "NIFTY 50"}),
                             {"ok": True})

    def test_call_tool_decodes_sse(self):
        body = b"event: message\ndata: " + tool_payload({"ok": 2}) + b"\n\n"
        response = FakeResponse(body)
        response.headers = {"Content-Type": "text/event-stream"}
        with patch.object(livemcp.urllib.request, "urlopen", return_value=response):
            self.assertEqual(livemcp.call_tool("cm_get_live_indices", {"group": "sectoral"}),
                             {"ok": 2})

    def test_equity_adapter_publishes_real_index_fields_but_stays_unavailable(self):
        calls = []

        def client(name, args=None):
            calls.append((name, args))
            label = args["indexName"]
            return {
                "nseTimestamp": "14-Dec-2026 10:30:00",
                "index": {
                    "last": 100.0,
                    "change": 1.0,
                    "percChange": 1.01,
                    "previousClose": 99.0,
                },
            }

        snapshot = livemcp.fetch_equity_lab(client)
        self.assertEqual(snapshot["state"], "unavailable")
        self.assertEqual(snapshot["available"]["nifty_50"]["last"], 100.0)
        self.assertIn("five_minute_stock_candles", snapshot["missing_fields"])
        self.assertEqual(len(calls), 3)

    def test_equity_adapter_keeps_diagnostics_when_one_index_feed_fails(self):
        def client(name, args=None):
            if args["indexName"] == "INDIA VIX":
                raise RuntimeError("down")
            return {
                "nseTimestamp": "14-Dec-2026 10:30:00",
                "index": {"last": 100.0, "percChange": 1.01},
            }

        snapshot = livemcp.fetch_equity_lab(client)
        self.assertEqual(snapshot["state"], "unavailable")
        self.assertEqual(snapshot["available"]["nifty_50"]["last"], 100.0)
        self.assertNotIn("india_vix", snapshot["available"])

    def test_equity_adapter_drops_malformed_or_null_diagnostics(self):
        snapshot = livemcp.fetch_equity_lab(
            lambda *a, **k: {"index": {"last": None, "change": float("nan")}}
        )
        self.assertEqual(snapshot["state"], "unavailable")
        self.assertEqual(snapshot["available"], {})
        self.assertEqual(snapshot["signals"], [])

    def test_equity_adapter_fails_closed_without_synthesising_fields(self):
        snapshot = livemcp.fetch_equity_lab(
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
        )
        self.assertEqual(snapshot["state"], "unavailable")
        self.assertEqual(snapshot["available"], {})
        self.assertEqual(snapshot["signals"], [])

    def test_fetch_live_is_injectable_and_fails_closed(self):
        calls = []

        def client(name, args=None):
            calls.append(name)
            if name == "cm_get_index_quote":
                return {"nseTimestamp": "07-Dec-2026 15:40:00", "index": {"last": 25921.2}}
            if name == "cm_get_live_indices":
                return {"indices": {"sectoral": [{"indexName": "NIFTY IT", "percChange": 4.6}]}}
            return {"equityIndices": {"rose": 110, "fell": 11}}

        live = livemcp.fetch_live(client)
        self.assertEqual(live["state"], "ok")
        self.assertEqual(live["nifty"]["last"], 25921.2)
        self.assertEqual(live["sector_indices"][0]["indexName"], "NIFTY IT")
        self.assertEqual(len(calls), 3)
        self.assertEqual(livemcp.fetch_live(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))),
                         {"state": "unavailable", "reason": "down"})


if __name__ == "__main__":
    unittest.main()
