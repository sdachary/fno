"""Cloud research run: continuous chain → real labels → sealed go/no-go.

Dispatch-only and stateless: chains are read from Oracle (persisted by
`fetch_chain`/`fetch_range`), the index cache from Oracle, and every result is
appended to Oracle. No local archive, no fixture prices, no order path. The
baseline never enters the decision path; advisory tev is calibrated beside it.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fno import labels, oracle, research, trading  # noqa: E402


def fallback_lot_timeline(trading_cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Effective-dated lot sizes from owner config, oldest first."""
    cutover = date.fromisoformat(str(trading.require(trading_cfg, "execution.lot_fallback_cutover")))
    return [
        {"symbol": "NIFTY", "from": "1900-01-01",
         "lot": int(trading.require(trading_cfg, "execution.lot_fallback_before"))},
        {"symbol": "NIFTY", "from": cutover.isoformat(),
         "lot": int(trading.require(trading_cfg, "execution.lot_fallback_nifty"))},
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, default=date(2024, 7, 5))
    parser.add_argument("--end", type=date.fromisoformat,
                        default=datetime.now(timezone.utc).date() - timedelta(days=1))
    parser.add_argument("--config", default=ROOT / "config/eval.toml", type=pathlib.Path)
    parser.add_argument("--skip-fetch", action="store_true",
                        help="use chains already persisted in Oracle")
    parser.add_argument("--count-only", action="store_true",
                        help="print how many chains are already persisted and exit")
    args = parser.parse_args(argv)

    conn = oracle.connect()
    oracle.apply_schema(conn)
    if args.count_only:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*), MIN(session_date), MAX(session_date) FROM option_chain "
                "WHERE symbol = 'NIFTY' AND session_date BETWEEN :a AND :b",
                a=args.start.isoformat(), b=args.end.isoformat(),
            )
            row = cur.fetchone()
        print(json.dumps({"count": int(row[0]), "first": row[1], "last": row[2]}))
        return 0
    trading_cfg = trading.load_trading(ROOT / "config/trading.toml")
    eval_cfg = research.load_eval_config(str(args.config))
    fetch = {"stored": 0, "missing": 0, "skipped": 0} if args.skip_fetch else research.fetch_range(
        conn, args.start, args.end
    )

    dates = research.chain_dates(conn, args.start, args.end)
    bars = oracle.load_index_cache(conn, "archive", "NIFTY") or []
    sessions = research.build_sessions(conn, dates, bars)
    conditions = {
        "config_version": "research-continuous-v1",
        "dte_min": trading.require(trading_cfg, "execution.dte_min"),
        "dte_max": trading.require(trading_cfg, "execution.dte_max"),
    }
    policy = trading.load_trading(ROOT / "config/policy.toml")
    capital = float(trading.require(policy, "capital.paper_capital_inr"))
    risk_inr = capital * float(trading.require(policy, "risk.max_risk_per_trade_pct")) / 100.0
    slippage = float(trading.require(trading_cfg, "execution.slippage_inr"))
    built = labels.build_labels(
        sessions=sessions, conditions=conditions, risk_inr=risk_inr,
        lot_timeline=fallback_lot_timeline(trading_cfg), capital_inr=capital,
        half_spread=slippage, slippage=slippage,
        stop_pct=float(trading.require(trading_cfg, "execution.stop_pct")),
        target_inr=float(trading.require(trading_cfg, "execution.target_inr")),
        min_volume=int(trading.require(trading_cfg, "execution.min_volume")),
    )
    result: dict[str, Any] = research.evaluate(built, eval_cfg)
    result["window"] = {"start": args.start.isoformat(), "end": args.end.isoformat()}
    result["diagnostics"] = {
        "chains_fetched": fetch["stored"], "fetch_missing": fetch["missing"],
        "chains_in_window": len(dates), "sessions_with_index": len(sessions),
        "labels": len(built),
    }
    print(json.dumps(result, indent=2, default=str))
    oracle.append_json(conn, "model_evaluation", session_date=args.end.isoformat(),
                       state=str(result["state"]), payload=result)
    # An honest go/no-go NO with a stored measurement is a successful research
    # run, not a crash. rc 2 is reserved for a result with no evidence at all.
    if result["state"] == "ok" or (result["state"] == "blocked"
                                   and result.get("frozen_test_score")):
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
