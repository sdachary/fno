"""Offline tests for the Oracle-backed research cycle store."""

import unittest
from unittest.mock import patch

from fno import cycle, oracle, oracle_cycle, runner
from fno.strategy import Strategy


class TestOracleCycle(unittest.TestCase):
    def setUp(self):
        self.rows: dict[str, list] = {name: [] for name in oracle.AUDIT_TABLES}
        self.append_patch = patch.object(oracle, "append_json", side_effect=self._append)
        self.load_patch = patch.object(oracle, "load_json", side_effect=self._load)
        self.append_patch.start()
        self.load_patch.start()
        self.addCleanup(self.append_patch.stop)
        self.addCleanup(self.load_patch.stop)

    def _append(self, conn, table, **columns):
        self.rows[table].append(dict(columns))

    def _load(self, conn, table, where="", params=None):
        return [row["payload"] for row in self.rows[table] if "payload" in row]

    def test_register_is_append_only_and_duplicates_refused(self):
        store = oracle_cycle.oracle_store(object())
        strategy = Strategy("s1", ("trend",), {}, "v1")
        store.register(strategy)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            store.register(strategy)
        self.assertEqual(len(self.rows["strategies"]), 1)

    def test_run_experiments_is_idempotent(self):
        store = oracle_cycle.oracle_store(object())
        strategy = Strategy("s1", ("trend",), {}, "v1")
        first = store.run_experiments([strategy], lambda s: {"net_expectancy": 1.0}, "c1")
        second = store.run_experiments([strategy], lambda s: {"net_expectancy": 1.0}, "c2")
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(len(self.rows["research_runs"]), 1)

    def test_full_cycle_writes_all_four_audit_tables(self):
        store = oracle_cycle.oracle_store(object())
        store.register(Strategy("s1", ("trend",), {"window": 1}, "v1"))
        result = cycle.run_cycle(
            runner.fixture_runner, store=store,
            min_expectancy_inr=0.0, cycle_id="c1",
        )
        self.assertEqual(result["evaluated"], 1)
        for table in ("research_runs", "weakness", "feedback"):
            self.assertTrue(self.rows[table], table)


if __name__ == "__main__":
    unittest.main()
