"""End-to-end offline test of the closed research loop (G1)."""

import json
import tempfile
import unittest
from pathlib import Path

from fno.cycle import run_cycle
from fno.experiments import load_runs
from fno.runner import fixture_runner
from fno.sensitivity import load_weakness
from fno.strategy import Strategy, load_strategies, register_strategy


class TestResearchCycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.registry = root / "registry.jsonl"
        self.runs = root / "runs.jsonl"
        self.weakness = root / "weakness.jsonl"
        self.feedback = root / "feedback.jsonl"
        self.conditions = root / "conditions.toml"
        self.conditions.write_text('config_version = "cycle-v1"\n')
        register_strategy(
            Strategy("root", ("rsi",), {"window": 1}, "cycle-v1"),
            self.registry, self.conditions,
        )

    def cycle(self, runner=fixture_runner, cid="cycle-1", control_runner=None):
        return run_cycle(
            runner,
            strategies_path=self.registry,
            runs_path=self.runs,
            weakness_path=self.weakness,
            feedback_path=self.feedback,
            conditions_path=self.conditions,
            min_expectancy_inr=0.0,
            cycle_id=cid,
            control_runner=control_runner,
        )

    def test_one_cycle_evaluates_critiques_monitors_and_learns(self):
        result = self.cycle()
        self.assertEqual(result["evaluated"], 1)
        self.assertEqual(result["variants"], 2)
        self.assertTrue(any(f["reason"] == "sign_flip" for f in result["findings"]), result)
        self.assertTrue(any(s["signal"] == "retune_candidate" for s in result["signals"]), result)
        self.assertEqual(len(result["children"]), 1)

        runs = load_runs(self.runs)
        self.assertEqual([r["strategy_id"] for r in runs],
                         ["root", "root-sens-windowx0.5", "root-sens-windowx2.0"])
        self.assertTrue(all(r["cycle_id"] == "cycle-1" for r in runs))

        findings = load_weakness(self.weakness)
        flip = next(f for f in findings if f["reason"] == "sign_flip")
        self.assertEqual(flip["variant_parameters"], {"window": 0.5})
        self.assertEqual(flip["cycle_id"], "cycle-1")

        rows = [json.loads(line) for line in self.feedback.read_text().splitlines()]
        self.assertTrue(any(r["signal"] == "retune_candidate" for r in rows), rows)
        self.assertTrue(all(r["cycle_id"] == "cycle-1" for r in rows))

        strategies = load_strategies(self.registry)
        child = next(s for s in strategies if s.strategy_id in result["children"])
        self.assertEqual(child.parent_id, "root")
        self.assertEqual(child.parameters, {"window": 0.5})
        self.assertEqual(child.status, "candidate")
        self.assertEqual(strategies[0].parameters, {"window": 1})

    def test_each_cycle_evaluates_only_new_candidates_and_rejected_rows_are_not_rerun(self):
        self.cycle()
        second = self.cycle(cid="cycle-2")
        self.assertEqual(second["evaluated"], 1)  # the child created by feedback
        self.assertEqual(second["total_runs"], 6)  # it plus its two sensitivity variants
        third = self.cycle(cid="cycle-3")
        self.assertEqual(third["evaluated"], 0)  # its drop child is rejected
        self.assertEqual(third["total_runs"], 6)

    def test_failed_run_creates_investigate_signal_and_blocks_learning(self):
        def broken(strategy):
            raise RuntimeError("no data")

        result = self.cycle(runner=broken, cid="cycle-err")
        self.assertTrue(any(s["signal"] == "investigate_data" for s in result["signals"]), result)
        self.assertEqual(result["children"], [])
        self.assertTrue(result["blocked"])
        self.assertEqual(load_weakness(self.weakness), [])

    def test_variants_from_every_baseline_reach_monitoring(self):
        register_strategy(
            Strategy("second", ("macd",), {"window": 1}, "cycle-v1"),
            self.registry, self.conditions,
        )

        def flaky(strategy):
            if "-sens-" in strategy.strategy_id:
                raise RuntimeError("variant failed")
            return fixture_runner(strategy)

        result = self.cycle(runner=flaky)
        self.assertEqual(result["evaluated"], 2)
        self.assertEqual(result["variants"], 4)
        self.assertEqual(result["total_runs"], 6)
        self.assertEqual(sum(1 for s in result["signals"]
                             if s["signal"] == "investigate_data"), 4)

    def test_promotion_requires_a_random_control_and_blocks_without_one(self):
        result = self.cycle()
        self.assertTrue(any("random_control" in b for b in result["blocked"]), result)
        self.assertEqual(result["promotions"], [])

    def test_a_candidate_with_a_real_control_can_be_promoted(self):
        def control(strategy):
            return {"net_expectancy": -5.0, "p_value": 0.001}

        result = self.cycle(cid="cycle-promote", control_runner=control)
        self.assertEqual(len(result["promotions"]), 1)
        self.assertTrue(result["promotions"][0]["promoted"], result)
        self.assertFalse(any("does_not_beat_random" in b for b in result["blocked"]))

    def test_no_order_or_live_fields_are_written_anywhere(self):
        self.cycle()
        for path in (self.registry, self.runs, self.weakness, self.feedback):
            text = path.read_text()
            for forbidden in ("order_placement", "live_trading", "\"order\""):
                self.assertNotIn(forbidden, text, path.name)


if __name__ == "__main__":
    unittest.main()
