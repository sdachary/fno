"""Offline tests for combinatorial indicator search (KAN-139)."""

import json
import tempfile
import unittest
from pathlib import Path

from fno.ideas import INDICATORS, candidate_names, generate_and_register, generate_candidates
from fno.strategy import load_strategies


class TestIdeaGeneration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registry = Path(self.tmp.name) / "registry.jsonl"
        self.conditions = Path(self.tmp.name) / "conditions.toml"
        self.conditions.write_text('config_version = "ideas-test-v1"\n')

    def test_candidate_names_are_complete_and_deterministic(self):
        names = candidate_names(2, ("rsi", "trend", "macd"))
        self.assertEqual(
            names,
            [
                ("rsi",), ("trend",), ("macd",),
                ("rsi", "trend"), ("rsi", "macd"), ("trend", "macd"),
            ],
        )
        self.assertEqual(len(candidate_names(2, INDICATORS)), 10 + 45)

    def test_unknown_indicator_and_bad_size_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "unknown indicator: ghost"):
            candidate_names(2, ("rsi", "ghost"))
        for bad in (0, 3, True):
            with self.assertRaisesRegex(ValueError, "unconfigured: max_size"):
                candidate_names(bad, ("rsi", "macd"))

    def test_candidates_are_unfitted_and_have_no_trading_parameters(self):
        candidates = generate_candidates(1, ("rsi",))
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].parameters, {})
        self.assertEqual(candidates[0].config_version, "")
        self.assertEqual(candidates[0].indicator_names, ("rsi",))

    def test_generate_and_register_is_append_only_and_idempotent(self):
        first = generate_and_register(self.registry, self.conditions, 2, ("rsi", "trend"))
        self.assertEqual(first, 3)
        self.assertEqual(len(load_strategies(self.registry)), 3)
        self.assertEqual(generate_and_register(self.registry, self.conditions, 2, ("rsi", "trend")), 0)
        self.assertEqual(len(load_strategies(self.registry)), 3)
        self.assertEqual(load_strategies(self.registry)[0].config_version, "ideas-test-v1")

    def test_registered_rows_carry_no_order_or_live_fields(self):
        generate_and_register(self.registry, self.conditions, 1, ("rsi",))
        row = json.loads(self.registry.read_text().splitlines()[0])
        for forbidden in ("order", "execute", "live_trading", "order_placement"):
            self.assertNotIn(forbidden, row)


if __name__ == "__main__":
    unittest.main()
