"""Offline tests for the Oracle persistence wrapper (KAN-191/192)."""

import base64
import io
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fno import oracle


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def setinputsizes(self, **kwargs):
        self.calls.append(("setinputsizes", kwargs))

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

    def createlob(self, lob_type):
        return FakeLob()

    def commit(self):
        self.commits += 1


class FakeLob:
    def __init__(self, text=""):
        self.chunks = []
        self.text = text

    def write(self, chunk, offset):
        self.chunks.append(chunk)
        self.text = "".join(self.chunks)

    def read(self, offset=1, amount=None):
        # oracledb 26.x: offset is the first positional arg, amount the second.
        start = max(offset - 1, 0)
        return self.text[start:] if amount is None else self.text[start:start + amount]

    def free(self):
        pass


class TestOracleWrapper(unittest.TestCase):
    def test_book_rows_are_appended_never_updated(self):
        conn = FakeConn()
        row = {"date": "2024-01-01", "provenance": "system", "suggestion": "NO_TRADE",
               "action": "NONE", "net_pnl_inr": None}
        oracle.append_book_row(conn, row)
        sql = next(c[0] for c in conn.cursors[0].calls if c[0].startswith(("INSERT", "MERGE")))
        self.assertIn("INSERT INTO book_rows", sql)
        self.assertNotIn("UPDATE", sql)
        self.assertEqual(conn.commits, 1)

    def test_load_book_decodes_clobs_and_strings(self):
        row = {"date": "2024-01-01"}
        self.assertEqual(oracle.load_book(FakeConn([(json.dumps(row),)])), [row])

    def test_manifest_is_idempotent_per_feed_and_date(self):
        conn = FakeConn()
        oracle.upsert_manifest(conn, "fo", {"date": "2024-01-01", "status": "ok"})
        sql = next(c[0] for c in conn.cursors[0].calls if c[0].startswith(("INSERT", "MERGE")))
        self.assertIn("MERGE INTO manifest", sql)
        self.assertIn("feed", sql)
        self.assertEqual(conn.commits, 1)

    def test_config_and_index_cache_round_trip(self):
        conn = FakeConn([(json.dumps([{"close": 1.0}]),)])
        self.assertEqual(oracle.load_index_cache(conn, "2024-01-01", "NIFTY"),
                         [{"close": 1.0}])
        conn = FakeConn([(json.dumps(42),)])
        self.assertEqual(oracle.load_config(conn, "target"), 42)

    def test_load_index_cache_reads_the_whole_clob(self):
        bars = [{"date": f"2020-01-{(i % 28) + 1:02d}", "close": i} for i in range(1476)]
        conn = FakeConn([(FakeLob(json.dumps(bars)),)])
        self.assertEqual(len(oracle.load_index_cache(conn, "archive", "NIFTY")), 1476)

    def test_load_index_cache_does_not_pass_read_argument_as_offset(self):
        # read(65536) means "start at char 65536" in oracledb, not "read 65536
        # chars": it empties small CLOBs and loops forever on large ones.
        class SpyLob(FakeLob):
            def __init__(self, text):
                super().__init__(text)
                self.calls = []

            def read(self, offset=1, amount=None):
                self.calls.append((offset, amount))
                return super().read(offset, amount)

        lob = SpyLob(json.dumps([{"date": "2024-01-01", "close": 1.0}]))
        conn = FakeConn([(lob,)])
        self.assertEqual(oracle.load_index_cache(conn, "archive", "NIFTY"),
                         [{"date": "2024-01-01", "close": 1.0}])
        self.assertEqual(lob.calls, [(1, None)])

    def test_empty_and_invalid_clob_return_an_empty_cache(self):
        empty = oracle.load_index_cache(FakeConn([(FakeLob("   "),)]), "archive", "NIFTY")
        self.assertEqual(empty, [])
        invalid = oracle.load_index_cache(FakeConn([(FakeLob("not json"),)]), "archive", "NIFTY")
        self.assertEqual(invalid, [])

    def test_base64_wallet_zip_is_extracted_to_a_directory(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("cwallet.sso", b"wallet")
            z.writestr("tnsnames.ora", b"FNO = (DESCRIPTION=)")
        captured = {}

        def fake_connect(**kwargs):
            captured.update(kwargs)
            return "connection"

        fake = types.SimpleNamespace(connect=fake_connect)
        env = {
            "ORACLE_USER": "FNO", "ORACLE_PASSWORD": "secret",
            "ORACLE_DSN": "FNO_high",
            "ORACLE_WALLET_BASE64": base64.b64encode(buf.getvalue()).decode(),
        }
        with patch.dict(sys.modules, {"oracledb": fake}), patch.dict(os.environ, env, clear=False):
            try:
                self.assertEqual(oracle.connect(), "connection")
                self.assertEqual(os.environ.get("TNS_ADMIN"), captured["wallet_location"])
                self.assertTrue(Path(captured["wallet_location"]).is_dir())
                self.assertEqual(
                    sorted(p.name for p in Path(captured["wallet_location"]).iterdir()),
                    ["cwallet.sso", "tnsnames.ora"],
                )
            finally:
                for directory in list(oracle._WALLET_DIRS):
                    directory.cleanup()
                oracle._WALLET_DIRS.clear()
                oracle._WALLET_DIR = None
        self.assertNotIn("wallet_password", captured)

    def test_nested_wallet_anchor_becomes_tns_admin(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("WALLET/cwallet.sso", b"wallet")
            z.writestr("WALLET/tnsnames.ora", b"FNO = (DESCRIPTION=)")
        captured = {}

        def fake_connect(**kwargs):
            captured.update(kwargs)
            return "connection"

        fake = types.SimpleNamespace(connect=fake_connect)
        env = {
            "ORACLE_USER": "FNO", "ORACLE_PASSWORD": "secret",
            "ORACLE_DSN": "FNO_high",
            "ORACLE_WALLET_BASE64": base64.b64encode(buf.getvalue()).decode(),
        }
        with patch.dict(sys.modules, {"oracledb": fake}), patch.dict(os.environ, env, clear=False):
            try:
                self.assertEqual(oracle.connect(), "connection")
                self.assertTrue(Path(os.environ["TNS_ADMIN"], "tnsnames.ora").exists())
                self.assertEqual(os.environ["TNS_ADMIN"], captured["wallet_location"])
                self.assertTrue(Path(captured["wallet_location"], "cwallet.sso").exists())
            finally:
                for directory in list(oracle._WALLET_DIRS):
                    directory.cleanup()
                oracle._WALLET_DIRS.clear()
                oracle._WALLET_DIR = None

    def test_multiple_connections_keep_every_wallet_directory(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("cwallet.sso", b"wallet")
            z.writestr("tnsnames.ora", b"FNO = (DESCRIPTION=)")
        fake = types.SimpleNamespace(connect=lambda **kwargs: "connection")
        env = {
            "ORACLE_USER": "FNO", "ORACLE_PASSWORD": "secret",
            "ORACLE_DSN": "FNO_high",
            "ORACLE_WALLET_BASE64": base64.b64encode(buf.getvalue()).decode(),
        }
        with patch.dict(sys.modules, {"oracledb": fake}), patch.dict(os.environ, env, clear=False):
            try:
                first = Path(oracle.connect() and os.environ["TNS_ADMIN"])
                second = Path(oracle.connect() and os.environ["TNS_ADMIN"])
                self.assertEqual(len(oracle._WALLET_DIRS), 2)
                self.assertTrue((first / "tnsnames.ora").exists())
                self.assertTrue((second / "tnsnames.ora").exists())
            finally:
                for directory in list(oracle._WALLET_DIRS):
                    directory.cleanup()
                oracle._WALLET_DIRS.clear()
                oracle._WALLET_DIR = None

    def test_index_cache_writes_large_payload_as_one_clob(self):
        conn = FakeConn()
        oracle.put_index_cache(conn, "archive", "NIFTY", [{"close": i} for i in range(5000)])
        payload = "".join(conn.cursors[0].calls[-1][1]["j"].chunks)
        self.assertTrue(payload.startswith('[{"close": 0}'))
        self.assertTrue(payload.endswith("}]"))

    def test_apply_schema_skips_existing_objects(self):
        schema = Path(tempfile.mkdtemp()) / "schema.sql"
        # A semicolon inside a comment used to split a statement in half.
        schema.write_text("-- header; with a semicolon\nCREATE TABLE a (x NUMBER);\nCREATE TABLE b (y NUMBER);\n")

        class Cur:
            def __init__(self):
                self.statements = []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql):
                self.statements.append(sql)
                if "TABLE b" in sql:
                    error = Exception("name already used")
                    error.args = (types.SimpleNamespace(code=955),)
                    raise error

        class Conn:
            def __init__(self):
                self.cur = Cur()
                self.commits = 0

            def cursor(self):
                return self.cur

            def commit(self):
                self.commits += 1

        conn = Conn()
        with patch.object(oracle, "SCHEMA_FILE", schema):
            applied = oracle.apply_schema(conn)
        self.assertEqual(applied, 1)
        self.assertEqual(len(conn.cur.statements), 2)
        self.assertEqual(conn.commits, 1)

    def test_apply_schema_reraises_other_errors(self):
        schema = Path(tempfile.mkdtemp()) / "schema.sql"
        schema.write_text("CREATE TABLE a (x NUMBER);\n")

        class Cur:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql):
                error = Exception("ORA-00942")
                error.args = (types.SimpleNamespace(code=942),)
                raise error

        class Conn:
            def cursor(self):
                return Cur()

            def commit(self):
                self.fail("commit must not run after a schema error")

        with patch.object(oracle, "SCHEMA_FILE", schema):
            with self.assertRaises(Exception):
                oracle.apply_schema(Conn())

    def test_missing_config_returns_none(self):
        self.assertIsNone(oracle.load_config(FakeConn(), "missing"))

    def test_option_chain_round_trip_reads_the_whole_clob(self):
        record = {"date": "2026-12-16", "source": "nse_public_archive",
                  "status": "ok", "row_count": 2,
                  "rows": [{"SYMBOL": "NIFTY", "OPTION_TYP": "CE"}]}
        conn = FakeConn()
        oracle.put_option_chain(conn, "2026-12-16", "NIFTY", record)
        sql = next(c[0] for c in conn.cursors[0].calls if c[0].startswith("MERGE"))
        self.assertIn("MERGE INTO option_chain", sql)

        payload = FakeLob(json.dumps(record))
        loaded = oracle.load_option_chain(FakeConn([(payload,)]), "2026-12-16", "NIFTY")
        self.assertEqual(loaded, record)

    def test_empty_chain_is_never_persisted_and_missing_reads_none(self):
        with self.assertRaises(ValueError):
            oracle.put_option_chain(FakeConn(), "2026-12-16", "NIFTY", {"rows": []})
        self.assertIsNone(oracle.load_option_chain(FakeConn(), "2026-12-17", "NIFTY"))


if __name__ == "__main__":
    unittest.main()
