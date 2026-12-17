"""Verify a dispatched chain run from actual state, not from a green workflow.

Prints the persisted chain count and the decision code from the generated
snapshot, then fails if either says the run did not really decide. A green job
that published UNDECIDED is not evidence of a working feed.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from fno import oracle  # noqa: E402

UNDECIDED = ("no_index_data", "insufficient_history", "option_chain_unavailable",
             "option_chain_not_yet_published")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="verify a dispatched chain run")
    parser.add_argument("--day", type=date.fromisoformat,
                        default=datetime.now(timezone.utc).date())
    parser.add_argument("--signals", type=pathlib.Path, default=pathlib.Path("public/signals.json"))
    args = parser.parse_args(argv)

    conn = oracle.connect()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT row_count, source FROM option_chain "
            "WHERE session_date = :d AND symbol = 'NIFTY'",
            d=args.day.isoformat(),
        )
        row = cur.fetchone()
    chain_count = int(row[0]) if row else 0
    source = row[1] if row else None

    if not args.signals.exists():
        print(f"decision: MISSING ({args.signals} not generated)", file=sys.stderr)
        print(f"chain_count: {chain_count} source: {source}")
        return 1

    signals = json.loads(args.signals.read_text(encoding="utf-8"))
    published = [u for day in signals.get("days", [])
                 for u in day.get("updates", []) if u.get("published")]
    update = published[-1] if published else {}
    decision = update.get("decision", "MISSING")
    reason = update.get("no_trade_reason")
    has_contract = update.get("contract") is not None
    print(f"chain_count: {chain_count}")
    print(f"chain_source: {source}")
    print(f"decision: {decision}")
    print(f"no_trade_reason: {reason}")
    print(f"contract_present: {has_contract}")

    if chain_count == 0:
        print("VERIFY FAILED: no genuine chain was persisted", file=sys.stderr)
        return 1
    if reason in UNDECIDED or decision == "MISSING":
        print(f"VERIFY FAILED: decision is undecided ({reason})", file=sys.stderr)
        return 1
    if decision in ("bullish", "bearish", "neutral") and not has_contract:
        print("VERIFY FAILED: a TAKE decision has no priced contract", file=sys.stderr)
        return 1
    print("VERIFY OK: genuine chain persisted and a decision was made")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
