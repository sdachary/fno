"""Offline tests for the monitoring and feedback loop (KAN-143)."""

import json
import tempfile
import unittest
from pathlib import Path

from fno.monitor import SIGNALS, feedback_signals, monitor_once, summarize


class TestMonitoring(unittest.TestCase):
    def test_summary_counts_runs_findings_and_flagged_candidates(self):
        runs = [{"status": "ok", "strategy_id": "s1"},
                {"status": "error", "strategy_id": "s2", "error": "no data"}]
        findings = [{"strategy_id": "s1", "reason": "sign_flip"},
                    {"strategy_id": "s1", "reason": "no_edge"}]
        result = summarize(runs, findings)
        self.assertEqual(result["runs"], 2)
        self.assertEqual((result["ok"], result["errors"]), (1, 1))
        self.assertEqual(result["findings"], 2)
        self.assertEqual(result["flagged"], ["s1"])
        self.assertEqual(result["unexpected_status"], 0)

    def test_signals_map_closed_reasons_and_flag_unknown(self):
        findings = [
            {"strategy_id": "s1", "reason": "sign_flip", "detail": "10 -> -3"},
            {"strategy_id": "s2", "reason": "no_edge", "detail": "0"},
            {"strategy_id": "s3", "reason": "missing_metric", "detail": "none"},
            {"strategy_id": "s4", "reason": "mystery", "detail": "?"},
        ]
        signals = feedback_signals([{"status": "ok", "strategy_id": "s0"}], findings)
        self.assertEqual([s["signal"] for s in signals[:3]],
                         ["retune_candidate", "drop_candidate", "investigate_data"])
        self.assertEqual(signals[3]["signal"], "investigate_data")
        self.assertIn(signals[0]["signal"], SIGNALS)
        self.assertEqual(signals[0]["strategy_id"], "s1")

    def test_no_experiments_is_reported_not_silently_healthy(self):
        signals = feedback_signals([], [])
        self.assertEqual([s["signal"] for s in signals], ["no_experiments"])

    def test_monitor_once_appends_feedback_from_both_logs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            runs = root / "runs.jsonl"
            weakness = root / "weakness.jsonl"
            feedback = root / "feedback.jsonl"
            runs.write_text(json.dumps({"status": "error", "strategy_id": "s1",
                                        "error": "no data"}) + "\n")
            weakness.write_text(json.dumps({"strategy_id": "s2", "reason": "no_edge",
                                            "detail": "0"}) + "\n")
            result = monitor_once(runs, weakness, feedback)
            first_line = feedback.read_bytes().splitlines()[0]
            self.assertEqual(result["summary"]["errors"], 1)
            self.assertEqual([s["signal"] for s in result["signals"]],
                             ["investigate_data", "drop_candidate"])
            monitor_once(runs, weakness, feedback)
            self.assertEqual(feedback.read_bytes().splitlines()[0], first_line)
            self.assertEqual(len(feedback.read_text().splitlines()), 4)
            for row in (json.loads(x) for x in feedback.read_text().splitlines()):
                self.assertIn(row["signal"], SIGNALS)
                self.assertNotIn("order", row)
                self.assertNotIn("live_trading", row)


if __name__ == "__main__":
    unittest.main()
