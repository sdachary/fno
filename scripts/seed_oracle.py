"""One-time seed: migrate the current file-based data/ into Oracle (KAN-191).

Append-only sources are read, never rewritten. Requires ORACLE_* in the
environment (see fno/oracle.py); no secrets are printed or stored by this script.

    PYTHONPATH=src python3 scripts/seed_oracle.py
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fno import nse, oracle  # noqa: E402

BOOK = ROOT / "data/paper/book.jsonl"
FO_MANIFEST = ROOT / "data/nse/manifest.jsonl"
INDEX_MANIFEST = ROOT / "data/nse/index_manifest.jsonl"
INDEX_DIR = ROOT / "data/nse/index"


def main() -> int:
    conn = oracle.connect()
    book = nse.load_manifest(BOOK)
    fo = nse.load_manifest(FO_MANIFEST, feed="fo")
    idx = nse.load_manifest(INDEX_MANIFEST, feed="index")
    for row in book:
        oracle.append_book_row(conn, row)
    for record in fo:
        oracle.upsert_manifest(conn, "fo", record)
    for record in idx:
        oracle.upsert_manifest(conn, "index", record)
    bars = nse.read_index_bars(INDEX_DIR)
    if bars:
        oracle.put_index_cache(conn, "archive", "NIFTY", bars)
    print(f"seeded: book={len(book)} fo={len(fo)} index={len(idx)} bars={len(bars)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
