"""Fetch one genuine daily NIFTY chain from the public F&O archive into Oracle.

Dispatch-only: the runner is disposable, all state lives in Oracle, and every
credential is read from the environment by `oracle.connect()`. Nothing is
printed except counts and statuses — never a secret or a price fixture.

An empty fetch is not a chain. A fresh runner has no local archive, so a 404
(or a zero-row body) writes only the attempt to `manifest`; the existing chain
table is left untouched rather than erased.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from fno import oracle  # noqa: E402
from fno.datasources import NSEPublicArchiveSource  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="persist one genuine daily option chain")
    parser.add_argument("--day", type=date.fromisoformat,
                        default=datetime.now(timezone.utc).date())
    args = parser.parse_args(argv)

    conn = oracle.connect()
    # The live Oracle predates some tables (KAN-397). Applying the committed
    # DDL is idempotent (ORA-00955 is a no-op), so a fresh dispatch cannot die
    # with ORA-00942 when the chain table is not yet present.
    oracle.apply_schema(conn)

    record = NSEPublicArchiveSource().fetch_chain(args.day)
    rows = record["rows"]
    if not rows:
        oracle.upsert_manifest(conn, "chain", record)
        print(f"{record['date']} chain: no rows fetched; Oracle chain unchanged "
              f"(status={record['status']})", file=sys.stderr)
        return 0

    oracle.put_option_chain(conn, record["date"], "NIFTY", record)
    oracle.upsert_manifest(conn, "chain", {key: value for key, value in record.items()
                                           if key != "rows"})
    nifty_ce = sum(
        1 for row in rows
        if row.get("SYMBOL") == "NIFTY" and row.get("OPTION_TYP") == "CE"
    )
    print(f"{record['date']} chain: {len(rows)} rows persisted "
          f"({nifty_ce} NIFTY CE), source={record['source']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
