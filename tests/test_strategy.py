"""Offline tests for the strategy scaffold (KAN-140)."""

import tempfile
import unittest
from pathlib import Path

from fno.strategy import Strategy, load_config_version, load_strategies, register_strategy


class TestStrategyRegistry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registry = Path(self.tmp.name) / "data" / "strategies" / "registry.jsonl"

    def strategy(self, **overrides):
        row = {
            "strategy_id": "s1",
            "indicator_names": ("trend", "rsi"),
            "parameters": {"momentum_window": 10},
            "config_version": "unit-test-v1",
        }
        row.update(overrides)
        return Strategy(**row)

    def test_register_appends_without_rewriting_earlier_rows(self):
        register_strategy(self.strategy(), self.registry)
        first = self.registry.read_bytes()
        register_strategy(self.strategy(strategy_id="s2", parent_id="s1"), self.registry)
        self.assertEqual(self.registry.read_bytes().splitlines()[0], first.strip())
        self.assertEqual(len(self.registry.read_text().splitlines()), 2)

    def test_missing_metadata_is_refused_before_any_write(self):
        with self.assertRaisesRegex(ValueError, "unconfigured: strategy_id"):
            register_strategy(self.strategy(strategy_id=""), self.registry)
        self.assertFalse(self.registry.exists())

    def test_config_version_comes_from_conditions_toml(self):
        conditions = Path(self.tmp.name) / "conditions.toml"
        conditions.write_text('config_version = "from-config-v1"\n')
        self.assertEqual(load_config_version(conditions), "from-config-v1")
        register_strategy(
            self.strategy(config_version=""), self.registry, conditions_path=conditions
        )
        self.assertEqual(load_strategies(self.registry)[0].config_version, "from-config-v1")

    def test_missing_config_version_fails_closed(self):
        conditions = Path(self.tmp.name) / "conditions.toml"
        conditions.write_text("# no version here\n")
        with self.assertRaisesRegex(ValueError, "unconfigured: config_version"):
            register_strategy(self.strategy(config_version=""), self.registry, conditions)

    def test_unknown_parent_and_duplicate_id_are_refused(self):
        with self.assertRaisesRegex(ValueError, "unknown parent_id: ghost"):
            register_strategy(self.strategy(parent_id="ghost"), self.registry)
        register_strategy(self.strategy(), self.registry)
        with self.assertRaisesRegex(ValueError, "duplicate strategy_id: s1"):
            register_strategy(self.strategy(), self.registry)
        self.assertEqual(len(self.registry.read_text().splitlines()), 1)

    def test_load_round_trip_preserves_types_and_parent_chain(self):
        register_strategy(self.strategy(), self.registry)
        register_strategy(
            self.strategy(strategy_id="s2", parent_id="s1", status="candidate"),
            self.registry,
        )
        rows = load_strategies(self.registry)
        self.assertEqual(rows[0].indicator_names, ("trend", "rsi"))
        self.assertEqual(rows[0].parameters, {"momentum_window": 10})
        self.assertEqual(rows[1].parent_id, "s1")
        self.assertEqual(rows[1].status, "candidate")

    def test_malformed_row_fails_closed(self):
        self.registry.parent.mkdir(parents=True)
        self.registry.write_text('{"strategy_id": "s1"}\n')
        with self.assertRaisesRegex(ValueError, "line 1"):
            load_strategies(self.registry)


if __name__ == "__main__":
    unittest.main()
