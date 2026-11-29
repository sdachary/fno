"""Tests for the Phase 4 model interface."""

import os
import unittest
import tempfile
import json
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()