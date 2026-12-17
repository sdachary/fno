"""Offline tests for continuous labels, sealed testing and tev calibration."""

import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fno import baseline, models, oracle, research, trading


class FakeCursor:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.calls = []

    def execute(self, sql, **params):
        self.calls.append((sql, params))

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def __iter__(self):
        return iter(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConn:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.cursors = []
        self.commits = 0

    def cursor(self):
        cur = FakeCursor(self.rows)
        self.cursors.append(cur)
        return cur

    def commit(self):
        self.commits += 1


def _entry(i):
    """A vectorisable label whose outcome flips at rsi 50."""
    positive = i % 2 == 0
    return {
        "date": date(2024, 8, 1).fromordinal(date(2024, 8, 1).toordinal() + i).isoformat(),
        "features": {
            "trend": "up" if positive else "down",
            "rsi": 60.0 if positive else 40.0,
            "macd": 1.0, "macd_signal": 0.5, "atr_pct": 1.0, "volume_ratio": 1.0,
            "dte": 5.0, "breadth": 0.0, "put_call_ratio": 1.0, "oi_change": 0.0,
        },
        "contract": {"expiry": "2024-09-01", "strike": 25000.0, "right": "CE"},
        "labels": {"h1": {"net_return_inr": 100.0 if positive else -100.0}},
    }


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return json.dumps({"decision": "TAKE", "confidence": 0.8}).encode()


class TestResearch(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.config = Path(self.dir.name, "eval.toml")
        self.config.write_text(
            '[split]\ntrain_fraction = 0.67\n'
            '[go_no_go]\nbrier_threshold = 0.25\nmin_labels = 50\n'
            '[tev]\nadvisory_only = true\n', encoding="utf-8"
        )

    def tearDown(self):
        self.dir.cleanup()

    def test_split_is_chronological_disjoint_and_seals_the_test(self):
        items = list(range(100))
        train, validation, frozen = research.split_three(items, 0.67)
        self.assertEqual((len(train), len(validation), len(frozen)), (67, 16, 17))
        self.assertEqual(frozen, list(range(83, 100)))
        self.assertFalse(set(frozen) & set(train))
        self.assertFalse(set(frozen) & set(validation))

    def test_missing_config_fails_closed(self):
        self.config.write_text("[split]\ntrain_fraction = 0.67\n", encoding="utf-8")
        with self.assertRaises(trading.Unconfigured) as caught:
            research.eval_numbers(research.load_eval_config(str(self.config)))
        self.assertEqual(caught.exception.key, "go_no_go.brier_threshold")

    def test_evaluate_stores_brier_reliability_and_never_uses_test_for_fitting(self):
        entries = [_entry(i) for i in range(120)]
        with patch.dict(os.environ, {}, clear=True):
            result = research.evaluate(entries, research.load_eval_config(str(self.config)))
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["n_labels"], 120)
        self.assertEqual(result["train"] + result["validation"] + result["frozen_test"], 120)
        self.assertIn("brier_score", result["frozen_test_score"])
        self.assertTrue(result["frozen_test_score"]["reliability"])
        self.assertEqual(result["frozen_test_score"]["tev"]["state"], "unavailable")

    def test_single_class_labels_block_the_fit_but_record_a_base_rate(self):
        entries = [{**_entry(i), "labels": {"h1": {"net_return_inr": -100.0}}}
                   for i in range(120)]
        with patch.dict(os.environ, {}, clear=True):
            result = research.evaluate(entries, research.load_eval_config(str(self.config)))
        self.assertEqual(result["state"], "blocked")
        self.assertIn("single-class", result["reason"])
        self.assertEqual(result["class_balance"], {"positive": 0, "negative": 80})
        self.assertEqual(result["frozen_test_score"]["model"], "base_rate_control")
        self.assertIn("brier_score", result["frozen_test_score"])

    def test_tev_is_advisory_only_and_skips_cleanly_without_endpoint(self):
        entries = [_entry(i) for i in range(3)]
        config = research.load_eval_config(str(self.config))
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(research.tev_probabilities(entries, config))

    def test_tev_probabilities_are_collected_when_endpoint_is_configured(self):
        entries = [_entry(i) for i in range(3)]
        config = research.load_eval_config(str(self.config))
        here = os.getcwd()
        os.chdir(self.dir.name)
        try:
            with patch.dict(os.environ, {"OLLAMA_BASE_URL": "http://example"}):
                with patch.object(models.urllib.request, "urlopen", return_value=FakeResponse()):
                    values = research.tev_probabilities(entries, config)
            self.assertEqual(values, [0.8, 0.8, 0.8])
        finally:
            os.chdir(here)

    def test_model_evaluation_is_an_append_only_audit_table(self):
        conn = FakeConn()
        oracle.append_json(conn, "model_evaluation", session_date="2026-12-16",
                           state="ok", payload={"brier_score": 0.1})
        sql = next(c[0] for c in conn.cursors[0].calls if c[0].startswith("INSERT"))
        self.assertIn("INSERT INTO model_evaluation", sql)
        self.assertNotIn("UPDATE", sql)

    def test_build_sessions_reads_only_oracle_and_links_next_rows(self):
        record = {"rows": [
            {"SYMBOL": "NIFTY", "OPEN": "100", "EXPIRY_DT": "05-Sep-2024"},
            {"SYMBOL": "OTHER", "OPEN": "10"},
        ]}
        conn = FakeConn()
        bars = [{"date": "2024-08-01", "close": 1.0}, {"date": "2024-08-02", "close": 2.0}]
        with patch.object(oracle, "load_option_chain", return_value=record) as load:
            sessions = research.build_sessions(conn, ["2024-08-01", "2024-08-02"], bars)
        self.assertEqual(len(sessions), 2)
        self.assertEqual(len(sessions[0]["rows"]), 1)
        self.assertIs(sessions[0]["next_rows"], sessions[1]["rows"])
        self.assertIsNone(sessions[-1]["next_rows"])
        self.assertEqual(load.call_count, 2)


if __name__ == "__main__":
    unittest.main()
