"""Close open paper trades against the archived option chain (append-only).

Requires the derived archive cache built by `build_backtest_cache.py`. The
committed 300-bar fixture is deliberately NOT used: settling a real paper trade
against fixture prices would publish a P&L that never happened.

    PYTHONPATH=src python scripts/settle_paper.py           # dry run
    PYTHONPATH=src python scripts/settle_paper.py --apply   # append closes
"""

from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from fno import oracle, paper, trading  # noqa: E402

import build_backtest_cache as cache_builder  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="settle open paper option trades")
    parser.add_argument("--apply", action="store_true",
                        help="append settlement rows to the Oracle book")
    args = parser.parse_args(argv)

    cache = ROOT / cache_builder.CACHE
    if not cache.exists():
        raise SystemExit(
            f"{cache} is missing; build the real archive cache first. "
            "The committed fixture must never price a paper trade.")
    config = trading.load_trading()
    data = cache_builder.load(cache)
    conn = oracle.connect()
    book = oracle.load_book(conn)
    closes = paper.settle_open_positions(
        book, data["sessions"],
        stop_pct=float(trading.require(config, "execution.stop_pct")),
        target_inr=float(trading.require(config, "execution.target_inr")),
        slippage=float(trading.require(config, "execution.slippage_inr")),
    )
    open_entries = sum(
        1 for row in book if row.get("action") == "TAKE" and row.get("net_pnl_inr") is None
    )
    print(f"open entries {open_entries}; new settlements {len(closes)}")
    for row in closes:
        print(f"{row['date']} {row['exit_reason']} {row['net_pnl_inr']:+.2f}")
    if args.apply:
        for row in closes:
            oracle.append_book_row(conn, row)
        print(f"appended {len(closes)} settlement rows")
    else:
        print("dry run — pass --apply to append")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
