"""Oracle persistence for a stateless daily job (KAN-191/192).

The driver is imported lazily so this module, its tests and the rest of the repo
work without `oracledb` installed. Credentials come from the environment only:
ORACLE_USER, ORACLE_PASSWORD, ORACLE_DSN and (optionally) ORACLE_WALLET_BASE64.
A decoded wallet lives in a temp directory that is removed at process exit.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

_WALLET_DIR: tempfile.TemporaryDirectory[str] | None = None
_WALLET_DIRS: list[tempfile.TemporaryDirectory[str]] = []
SCHEMA_FILE = Path(__file__).resolve().parents[2] / "scripts" / "oracle_schema.sql"


def apply_schema(conn: Any) -> int:
    """Apply the committed DDL, skipping objects that already exist.

    The live schema predates the equity-lab tables: a run that only seeds data
    leaves `suggestions` absent and the daily job dies with ORA-00942. Oracle
    has no CREATE TABLE IF NOT EXISTS, so ORA-00955 (name already used) is the
    idempotent no-op. Returns the number of statements actually applied.
    """
    # Drop comment lines BEFORE splitting: a comment in the DDL contains a
    # semicolon, and a naive split sends a half-sentence to Oracle (ORA-00900).
    source = "\n".join(
        line for line in SCHEMA_FILE.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    )
    statements = [block.strip() for block in source.split(";") if block.strip()]
    applied = 0
    with conn.cursor() as cur:
        for statement in statements:
            try:
                cur.execute(statement)
            except Exception as exc:  # driver-specific ORA-00955
                if not hasattr(exc, "args") or not exc.args or \
                   getattr(exc.args[0], "code", None) != 955:
                    raise
            else:
                applied += 1
    conn.commit()
    return applied


def connect() -> Any:
    """Open a thin-mode connection; never logs or returns credentials."""
    global _WALLET_DIR
    wallet = os.environ.get("ORACLE_WALLET_BASE64")
    if wallet:
        # The secret is base64 of the wallet ZIP downloaded from Oracle. It
        # must be extracted into a directory: writing the decoded bytes onto
        # the directory path itself fails before any connection is attempted.
        _WALLET_DIR = tempfile.TemporaryDirectory(prefix="fno-oracle-")
        # Keep every extracted wallet alive for the process lifetime. Replacing
        # a single global left an earlier connection's TNS directory deleted.
        _WALLET_DIRS.append(_WALLET_DIR)
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(wallet))) as archive:
            names = archive.namelist()
            archive.extractall(_WALLET_DIR.name)
        # Oracle ATP wallets often keep tnsnames.ora inside a nested folder.
        # Point TNS_ADMIN at the directory that actually contains the file;
        # pointing it at the ZIP root made thin mode report DPY-4026 even
        # though the wallet was decoded correctly.
        anchor = next(
            (name for name in names if Path(name).name.lower() == "tnsnames.ora"),
            None,
        )
        if anchor is None:
            anchor = next(
                (name for name in names if Path(name).name.lower() in
                 ("cwallet.sso", "ewallet.pem")),
                None,
            )
        wallet_dir = (
            Path(_WALLET_DIR.name, anchor).parent
            if anchor is not None
            else Path(_WALLET_DIR.name)
        )
        # TNS aliases need TNS_ADMIN, and the driver reads it at import time,
        # so this must happen BEFORE importing oracledb.
        os.environ["TNS_ADMIN"] = str(wallet_dir)
    else:
        wallet_dir = None

    if os.environ.get("FNO_ORACLE_DEBUG") == "1":
        debug_dir = wallet_dir if wallet is not None else Path(os.environ.get("TNS_ADMIN", "."))
        try:
            names = sorted(p.name for p in Path(debug_dir).iterdir())
        except OSError as exc:
            # A missing or unreadable TNS_ADMIN must not take the whole
            # connection down: this line is a diagnostic, not a gate.
            names = [f"<unreadable: {exc.strerror}>"]
        print(
            "ORACLE_WALLET_DEBUG dir=" + str(debug_dir)
            + " files=" + ",".join(names),
            file=sys.stderr,
        )

    import oracledb  # lazy: only a real Oracle run needs the driver

    kwargs: dict[str, Any] = {
        "user": os.environ["ORACLE_USER"],
        "password": os.environ["ORACLE_PASSWORD"],
        "dsn": os.environ["ORACLE_DSN"],
    }
    if wallet:
        kwargs["wallet_location"] = str(wallet_dir)
        password = os.environ.get("ORACLE_WALLET_PASSWORD")
        if password:
            kwargs["wallet_password"] = password
    return oracledb.connect(**kwargs)


def _clob_type() -> Any:
    # None keeps the wrapper usable with a fake connection in offline tests;
    # a real run always has the driver installed by the workflow.
    try:
        import oracledb
    except ImportError:
        return None
    return oracledb.DB_TYPE_CLOB


def append_book_row(conn: Any, row: dict[str, Any]) -> None:
    """Append one row; corrections are new rows, never updates."""
    with conn.cursor() as cur:
        cur.setinputsizes(j=_clob_type())
        cur.execute(
            "INSERT INTO book_rows (session_date, provenance, suggestion, action, "
            "config_version, payload) VALUES (:d, :p, :s, :a, :v, :j)",
            d=row["date"], p=row["provenance"], s=row["suggestion"], a=row["action"],
            v=row.get("config_version"), j=json.dumps(row, sort_keys=True),
        )
    conn.commit()


def load_book(conn: Any) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute("SELECT payload FROM book_rows ORDER BY row_id")
        return [json.loads(row[0].read() if hasattr(row[0], "read") else row[0])
                for row in cur]


def upsert_manifest(conn: Any, feed: str, record: dict[str, Any]) -> None:
    """Idempotent append for manifest attempts (one record per feed/date)."""
    with conn.cursor() as cur:
        cur.setinputsizes(j=_clob_type())
        cur.execute(
            "MERGE INTO manifest m USING "
            "(SELECT :f feed, :d session_date FROM dual) s "
            "ON (m.feed = s.feed AND m.session_date = s.session_date) "
            "WHEN MATCHED THEN UPDATE SET m.status = :st, m.payload = :j, "
            "m.updated_at = SYSTIMESTAMP "
            "WHEN NOT MATCHED THEN INSERT (feed, session_date, status, payload) "
            "VALUES (:f, :d, :st, :j)",
            f=feed, d=record["date"], st=record.get("status"),
            j=json.dumps(record, sort_keys=True),
        )
    conn.commit()


def load_manifest(conn: Any, feed: str) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute("SELECT payload FROM manifest WHERE feed = :f ORDER BY session_date", f=feed)
        return [json.loads(row[0].read() if hasattr(row[0], "read") else row[0])
                for row in cur]


def put_index_cache(conn: Any, session_date: str, symbol: str,
                    bars: list[dict[str, Any]]) -> None:
    """Replace a derived cache row, writing the CLOB in chunks.

    Binding a large JSON string in a MERGE silently truncates at 32,767 bytes,
    which looks like an empty/invalid cache on the next read. `EMPTY_CLOB()`
    plus chunked `write()` is the reliable path for a multi-hundred-KB payload.
    """
    # _clob_type() keeps the driver lazy: this test path uses a fake connection
    # and must work without oracledb installed, like every other function here.
    payload = json.dumps(bars)
    lob = conn.createlob(_clob_type())
    for offset in range(0, len(payload), 32000):
        lob.write(payload[offset:offset + 32000], offset + 1)
    with conn.cursor() as cur:
        cur.execute(
            "MERGE INTO index_cache c USING "
            "(SELECT :d session_date, :s symbol FROM dual) x "
            "ON (c.session_date = x.session_date AND c.symbol = x.symbol) "
            "WHEN MATCHED THEN UPDATE SET c.payload = :j "
            "WHEN NOT MATCHED THEN INSERT (session_date, symbol, payload) "
            "VALUES (:d, :s, :j)",
            d=session_date, s=symbol, j=lob,
        )
    conn.commit()


def load_index_cache(conn: Any, session_date: str, symbol: str) -> list[dict[str, Any]] | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT payload FROM index_cache WHERE session_date = :d AND symbol = :s",
            d=session_date, s=symbol,
        )
        row = cur.fetchone()
    if row is None:
        return None
    lob = row[0]
    if hasattr(lob, "read"):
        # oracledb's LOB.read(offset=1, amount=None) takes OFFSET first, not
        # amount: read(65536) would skip the first 64 KiB (and loop forever on
        # larger payloads). A bare read() returns the whole CLOB at any size.
        payload = lob.read()
    else:
        payload = lob
    if not payload or not payload.strip():
        # Empty or whitespace-only payload: treat as empty cache
        return []
    try:
        return json.loads(payload)
    except json.JSONDecodeError as exc:
        # Log the error and return empty cache rather than crashing
        print(f"WARNING: Failed to parse index cache JSON: {exc}", file=sys.stderr)
        return []


def put_option_chain(conn: Any, session_date: str, symbol: str,
                     record: dict[str, Any]) -> None:
    """Persist one genuine daily chain by date, chunked like the index cache.

    Callers must refuse an empty record: a missing session on a fresh runner is
    not a chain, and writing it would look like a real feed to `decide()`.
    """
    rows = record.get("rows") or []
    if not rows:
        raise ValueError("refusing to persist an empty option chain")
    payload = json.dumps(record)
    lob = conn.createlob(_clob_type())
    for offset in range(0, len(payload), 32000):
        lob.write(payload[offset:offset + 32000], offset + 1)
    with conn.cursor() as cur:
        cur.execute(
            "MERGE INTO option_chain c USING "
            "(SELECT :d session_date, :s symbol FROM dual) x "
            "ON (c.session_date = x.session_date AND c.symbol = x.symbol) "
            "WHEN MATCHED THEN UPDATE SET c.source = :src, c.row_count = :n, c.payload = :j, "
            "c.updated_at = SYSTIMESTAMP "
            "WHEN NOT MATCHED THEN INSERT (session_date, symbol, source, row_count, payload) "
            "VALUES (:d, :s, :src, :n, :j)",
            d=session_date, s=symbol, src=record.get("source", ""), n=len(rows), j=lob,
        )
    conn.commit()


def load_option_chain(conn: Any, session_date: str, symbol: str) -> dict[str, Any] | None:
    """Read the chain for one session, or None when it was never persisted."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT payload FROM option_chain WHERE session_date = :d AND symbol = :s",
            d=session_date, s=symbol,
        )
        row = cur.fetchone()
    if row is None:
        return None
    lob = row[0]
    payload = lob.read() if hasattr(lob, "read") else lob
    if not payload or not str(payload).strip():
        return None
    try:
        return json.loads(payload)
    except json.JSONDecodeError as exc:
        print(f"WARNING: invalid option chain payload for {session_date}: {exc}",
              file=sys.stderr)
        return None


def put_config(conn: Any, key: str, value: Any) -> None:
    with conn.cursor() as cur:
        cur.setinputsizes(v=_clob_type())
        cur.execute(
            "MERGE INTO config c USING (SELECT :k config_key FROM dual) x "
            "ON (c.config_key = x.config_key) "
            "WHEN MATCHED THEN UPDATE SET c.value = :v "
            "WHEN NOT MATCHED THEN INSERT (config_key, value) VALUES (:k, :v)",
            k=key, v=json.dumps(value),
        )
    conn.commit()


AUDIT_TABLES = ("strategies", "research_runs", "weakness", "feedback", "suggestions",
                "model_evaluation")


def append_json(conn: Any, table: str, **columns: Any) -> None:
    """Append one small JSON audit row to a fixed research table."""
    if table not in AUDIT_TABLES or not columns:
        raise ValueError("unknown audit table or empty row")
    names = ", ".join(columns)
    placeholders = ", ".join(f":{name}" for name in columns)
    values = {
        name: json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else value
        for name, value in columns.items()
    }
    with conn.cursor() as cur:
        cur.execute(f"INSERT INTO {table} ({names}) VALUES ({placeholders})", **values)
    conn.commit()


def load_json(
    conn: Any, table: str, where: str = "", params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Read audit rows, decoding their payload column."""
    if table not in AUDIT_TABLES:
        raise ValueError("unknown audit table")
    sql = f"SELECT payload FROM {table}"
    if where:
        sql += f" WHERE {where}"
    with conn.cursor() as cur:
        cur.execute(sql, **(params or {}))
        rows = list(cur)
    return [json.loads(row[0].read() if hasattr(row[0], "read") else row[0]) for row in rows]


def load_config(conn: Any, key: str) -> Any | None:
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM config WHERE config_key = :k", k=key)
        row = cur.fetchone()
    if row is None:
        return None
    value = row[0].read() if hasattr(row[0], "read") else row[0]
    return json.loads(value)
