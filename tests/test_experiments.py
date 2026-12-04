"""Offline tests for experiment automation (KAN-144)."""

import json
import tempfile
import unittest
from pathlib import Path

from fno.experiments import experiment_id, load_runs, run_experiments, run_registered
from fno.strategy import Strategy


class TestExperimentAutomation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runs = Path(self.tmp.name) / "runs.jsonl"
        self.registry = Path(self.tmp.name) / "registry.jsonl"
        self.candidates = [
            Strategy("s1", ("rsi",), {}, "cfg-v1"),
            Strategy("s2", ("trend",), {}, "cfg-v1"),
        ]

    def test_runs_all_candidates_and_is_idempotent(self):
        written = run_experiments(self.candidates, lambda s: {"net_expectancy": 1.0}, self.runs)
        self.assertEqual([r["strategy_id"] for r in written], ["s1", "s2"])
        self.assertEqual([r["status"] for r in written], ["ok", "ok"])
        self.assertEqual(run_experiments(self.candidates, lambda s: {}, self.runs), [])
        self.assertEqual(len(load_runs(self.runs)), 2)

    def test_failed_candidate_is_recorded_and_does_not_stop_the_batch(self):
        def runner(strategy):
            if strategy.strategy_id == "s1":
                raise RuntimeError("no data")
            return {"net_expectancy": 2.0}

        rows = run_experiments(self.candidates, runner, self.runs)
        self.assertEqual([r["status"] for r in rows], ["error", "ok"])
        self.assertIn("no data", rows[0]["error"])
        self.assertEqual(rows[1]["result"], {"net_expectancy": 2.0})

    def test_non_dict_result_is_an_error(self):
        rows = run_experiments(self.candidates[:1], lambda s: [1, 2], self.runs)
        self.assertEqual(rows[0]["status"], "error")

    def test_missing_runner_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "unconfigured: runner"):
            run_experiments(self.candidates, None, self.runs)
        self.assertFalse(self.runs.exists())

    def test_run_registered_uses_the_strategy_registry(self):
        with self.registry.open("w") as f:
            for strategy in self.candidates:
                f.write(json.dumps({
                    "strategy_id": strategy.strategy_id,
                    "indicator_names": list(strategy.indicator_names),
                    "parameters": strategy.parameters,
                    "config_version": strategy.config_version,
                    "parent_id": strategy.parent_id,
                    "status": strategy.status,
                    "created_at": strategy.created_at,
                }) + "\n")
        rows = run_registered(lambda s: {"net_expectancy": 3.0}, self.registry, self.runs)
        self.assertEqual([r["experiment_id"] for r in rows],
                         [experiment_id(s) for s in self.candidates])

    def test_rows_are_append_only_and_paper_only(self):
        run_experiments(self.candidates[:1], lambda s: {"net_expectancy": 1.0}, self.runs)
        first = self.runs.read_bytes()
        run_experiments(self.candidates[1:], lambda s: {"net_expectancy": 1.0}, self.runs)
        self.assertEqual(self.runs.read_bytes().splitlines()[0], first.strip())
        for row in load_runs(self.runs):
            self.assertNotIn("order", row)
            self.assertNotIn("live_trading", row)


if __name__ == "__main__":
    unittest.main()
