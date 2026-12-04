"""Offline tests for feedback becoming the next hypothesis (G3)."""

import tempfile
import unittest
from pathlib import Path

from fno.learning import apply_feedback
from fno.strategy import Strategy, load_strategies, register_strategy


class TestLearning(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registry = Path(self.tmp.name) / "registry.jsonl"
        self.conditions = Path(self.tmp.name) / "conditions.toml"
        self.conditions.write_text('config_version = "learn-v1"\n')
        register_strategy(
            Strategy("s1", ("rsi",), {"window": 1.0}, "learn-v1"),
            self.registry, self.conditions,
        )

    def test_retune_creates_a_child_and_never_edits_the_parent(self):
        first = self.registry.read_bytes()
        children, blocked = apply_feedback([{
            "signal": "retune_candidate", "strategy_id": "s1",
            "variant_parameters": {"window": 0.5}, "detail": "10 -> -3",
        }], self.registry, self.conditions)
        self.assertEqual(blocked, [])
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0].parent_id, "s1")
        self.assertEqual(children[0].parameters, {"window": 0.5})
        self.assertEqual(children[0].status, "candidate")
        self.assertEqual(self.registry.read_bytes().splitlines()[0], first.strip())
        self.assertEqual(load_strategies(self.registry)[0].parameters, {"window": 1.0})

    def test_drop_creates_a_rejected_child(self):
        children, blocked = apply_feedback([{
            "signal": "drop_candidate", "strategy_id": "s1", "detail": "no edge",
        }], self.registry, self.conditions)
        self.assertEqual(blocked, [])
        self.assertEqual(children[0].status, "rejected")
        self.assertEqual(children[0].parent_id, "s1")

    def test_investigate_data_blocks_and_creates_nothing(self):
        children, blocked = apply_feedback([{
            "signal": "investigate_data", "strategy_id": "s1", "detail": "run failed",
        }], self.registry, self.conditions)
        self.assertEqual(children, [])
        self.assertTrue(any("investigate_data blocked s1" in b for b in blocked), blocked)
        self.assertEqual(len(load_strategies(self.registry)), 1)

    def test_missing_parameters_and_unknown_strategy_are_blocked(self):
        children, blocked = apply_feedback([
            {"signal": "retune_candidate", "strategy_id": "s1"},
            {"signal": "retune_candidate", "strategy_id": "ghost",
             "variant_parameters": {"window": 2.0}},
        ], self.registry, self.conditions)
        self.assertEqual(children, [])
        self.assertTrue(any("unconfigured: variant_parameters" in b for b in blocked), blocked)
        self.assertTrue(any("unknown strategy_id: ghost" in b for b in blocked), blocked)


if __name__ == "__main__":
    unittest.main()
