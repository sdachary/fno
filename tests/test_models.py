"""Tests for the Phase 4 model interface."""

import os
import unittest
import tempfile
import json
import urllib.request
from pathlib import Path
from unittest.mock import patch

from fno import models


class TestModels(unittest.TestCase):
    """Test the model interface and implementations."""

    def test_null_model(self):
        """NullModel always returns NO_TRADE with zero confidence."""
        model = models.NullModel()
        self.assertEqual(model.model_name, "null")
        self.assertEqual(model.model_version, "1.0")

        request = models.DecisionRequest(
            features={"trend": 1.0, "rsi": 50.0},
            session_date="2024-01-01",
            contract={"expiry": "2024-01-25", "strike": 21000},
            config_version="test",
        )
        response = model.predict(request)
        self.assertEqual(response.decision, "NO_TRADE")
        self.assertEqual(response.confidence, 0.0)
        self.assertEqual(response.probabilities["NO_TRADE"], 1.0)

    def test_model_call_logging(self):
        """Verify model calls are logged to JSONL."""
        with tempfile.TemporaryDirectory() as tmpdir:
            # Change to temp dir so log file is created there
            old_cwd = os.getcwd()
            os.chdir(tmpdir)
            try:
                log_path = Path("logs") / "model_calls.jsonl"

                model = models.NullModel()
                request = models.DecisionRequest(
                    features={"trend": 1.0},
                    session_date="2024-01-01",
                    contract={},
                    config_version="test",
                )
                model.predict(request)

                # Check log file exists and has content
                self.assertTrue(log_path.exists())
                with log_path.open() as f:
                    line = f.readline().strip()
                record = json.loads(line)
                self.assertEqual(record["model_name"], "null")
                self.assertIn("call_id", record)
                self.assertIn("latency_ms", record)
            finally:
                os.chdir(old_cwd)

    def test_factory_function(self):
        """Test get_model factory."""
        null_model = models.get_model("null")
        self.assertIsInstance(null_model, models.NullModel)

        with self.assertRaises(ValueError):
            models.get_model("unknown_model")

    def test_decision_request_response_dataclasses(self):
        """Test DecisionRequest and DecisionResponse dataclasses."""
        request = models.DecisionRequest(
            features={"f1": 1.0},
            session_date="2024-01-01",
            contract={"expiry": "2024-01-25"},
            config_version="v1",
        )
        self.assertEqual(request.features["f1"], 1.0)

        response = models.DecisionResponse(
            call_id="test-123",
            probabilities={"TAKE": 0.7, "NO_TRADE": 0.3},
            decision="TAKE",
            confidence=0.7,
        )
        self.assertEqual(response.decision, "TAKE")
        self.assertEqual(response.confidence, 0.7)


class _Response:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


class OllamaShadowTest(unittest.TestCase):
    """The advisory challenger is logged, never authoritative, and skips cleanly."""

    def _request(self):
        return models.DecisionRequest(
            features={"trend": 1.0}, session_date="2024-01-01",
            contract={}, config_version="test",
        )

    def test_no_endpoint_means_no_call_and_no_advisory(self):
        with patch.dict(os.environ, {"OLLAMA_BASE_URL": ""}), \
             patch.object(urllib.request, "urlopen") as urlopen:
            self.assertIsNone(models.shadow_advisory(self._request()))
            urlopen.assert_not_called()

    def test_advisory_is_posted_to_systemone_and_logged(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["method"] = req.get_method()
            captured["body"] = json.loads(req.data)
            return _Response(b'{"decision": "TAKE", "confidence": 0.8}')

        with tempfile.TemporaryDirectory() as tmpdir, \
             patch.dict(os.environ, {"OLLAMA_BASE_URL": "http://127.0.0.1:11434/",
                                     "OLLAMA_MODEL": "tev1"}), \
             patch.object(urllib.request, "urlopen", fake_urlopen):
            cwd = os.getcwd()
            os.chdir(tmpdir)
            try:
                advisory = models.shadow_advisory(self._request())
                record = json.loads((Path(tmpdir) / "logs" / "model_calls.jsonl")
                                    .read_text().strip())
            finally:
                os.chdir(cwd)
        self.assertEqual(advisory["state"], "advisory")
        self.assertEqual(advisory["decision"], "TAKE")
        self.assertEqual(advisory["confidence"], 0.8)
        self.assertEqual(advisory["model"], "tev1")
        self.assertIn("Advisory only", advisory["note"])
        self.assertEqual(captured["url"], "http://127.0.0.1:11434/v1/systemone")
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["body"]["model"], "tev1")
        self.assertEqual(record["model_name"], "ollama-shadow")

    def test_broken_endpoint_is_unavailable_not_an_opinion(self):
        with tempfile.TemporaryDirectory() as tmpdir, \
             patch.dict(os.environ, {"OLLAMA_BASE_URL": "http://127.0.0.1:11434"}), \
             patch.object(urllib.request, "urlopen", side_effect=OSError("offline")):
            cwd = os.getcwd()
            os.chdir(tmpdir)
            try:
                advisory = models.shadow_advisory(self._request())
            finally:
                os.chdir(cwd)
        self.assertEqual(advisory["state"], "unavailable")
        self.assertIsNone(advisory["decision"])
        self.assertIsNone(advisory["confidence"])
        self.assertIn("offline", advisory["reason"])

    def test_factory_exposes_the_shadow_model(self):
        self.assertIsInstance(models.get_model("ollama-shadow"), models.OllamaShadowModel)


if __name__ == "__main__":
    unittest.main()