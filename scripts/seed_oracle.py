"""One-time seed: migrate the current file-based data/ into Oracle (KAN-191).

Append-only sources are read, never rewritten. Requires ORACLE_* in the
environment (see fno/oracle.py); no secrets are printed or stored by this script.

    PYTHONPATH=src python3 scripts/seed_oracle.py
"""

from __future__ import annotations

import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fno import nse, oracle  # noqa: E402

BOOK = ROOT / "data/paper/book.jsonl"
FO_MANIFEST = ROOT / "data/nse/manifest.jsonl"
INDEX_MANIFEST = ROOT / "data/nse/index_manifest.jsonl"
INDEX_DIR = ROOT / "data/nse/index"
# CI has no gitignored data/; these committed slices keep the seed meaningful.
FIXTURES = ROOT / "tests/fixtures"


def _source(path: pathlib.Path, name: str) -> pathlib.Path:
    return path if path.exists() else FIXTURES / name


def merge_index_cache(conn: Any, bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Grow the archive cache, never replace it with a smaller or shipped set.

    A fresh runner has no `data/nse/index` files. Without this guard the seed
    wrote the 300-bar CI fixture over the 1,468-session archive it was only
    meant to top up.
    """
    existing = oracle.load_index_cache(conn, "archive", "NIFTY") or []
    if not bars and not existing:
        # The fixture is only for a first seed; never mix it into real history.
        import pickle
        with (FIXTURES / "backtest_sessions.pkl").open("rb") as f:
            bars = pickle.load(f)["bars"]
    if not bars:
        return existing
    by_date = {b["date"]: b for b in existing}
    for bar in bars:
        by_date[bar["date"]] = bar
    merged = sorted(by_date.values(), key=lambda b: b["date"])
    if len(merged) < len(existing):
        return existing
    oracle.put_index_cache(conn, "archive", "NIFTY", merged)
    return merged


def main() -> int:
    conn = oracle.connect()
    # The live DB was seeded before the equity-lab tables were added; applying
    # the committed DDL here is idempotent and keeps schema drift out of runs.
    print(f"schema: {oracle.apply_schema(conn)} objects created")
    book = nse.load_manifest(_source(BOOK, "book.jsonl"))
    fo = nse.load_manifest(_source(FO_MANIFEST, "manifest.jsonl"), feed="fo")
    idx = nse.load_manifest(_source(INDEX_MANIFEST, "index_manifest.jsonl"), feed="index")
    recorded = oracle.load_book(conn)
    for row in book:
        # Idempotent: re-running the workflow must not double-count evidence.
        if any(existing == row for existing in recorded):
            continue
        oracle.append_book_row(conn, row)
        recorded.append(row)
    for record in fo:
        oracle.upsert_manifest(conn, "fo", record)
    for record in idx:
        oracle.upsert_manifest(conn, "index", record)
    bars = merge_index_cache(conn, nse.read_index_bars(INDEX_DIR))
    print(f"seeded: book={len(book)} fo={len(fo)} index={len(idx)} bars={len(bars)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
