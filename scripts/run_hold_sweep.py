"""Sweep the holding horizon and print it against the daily baseline.

Usage:
    PYTHONPATH=src python scripts/run_hold_sweep.py

The question this answers is narrow: does holding a position for more than one
session make the rejected Phase 3 edge less bad, or worse, or unchanged? The
gates stay exactly as frozen and the risk assumptions stay exactly as they were.
Only the horizon moves.

Every row is the same 865 sessions, the same entry rule and the same levels, so
the columns are comparable. The `1` row is the rejected daily result and is
printed first for that reason: a sweep whose best row is not compared against the
baseline it was meant to improve on is a sweep that can be quoted selectively.
"""

import pathlib
import sys
import tomllib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[0]))

from fno import backtest  # noqa: E402

import build_backtest_cache as cache_builder  # noqa: E402

CAPITAL = 100000.0
HORIZONS = (1, 2, 3, 4, 5, 7, 10)


def main() -> int:
    root = pathlib.Path(__file__).resolve().parents[1]
    conditions = tomllib.loads((root / "config/conditions.toml").read_text())
    data = cache_builder.load()
    sessions = data["sessions"]

    base = dict(
        conditions=conditions,
        risk_inr=850.0,
        lot_timeline=data["lot_timeline"],
        capital_inr=CAPITAL,
        slippage=0.5,
        stop_pct=0.03,
        target_inr=200.0,
        half_spread=1.0,
    )

    print(f"config            {conditions['config_version']} (unchanged)")
    print(f"sessions          {len(sessions)}"
          f"  ({sessions[0]['date']} .. {sessions[-1]['date']})")
    print("assumptions       identical in every row: half-spread 1.0 (no bid/ask in")
    print("                  archive), slippage 0.5, stop 3% of entry, target INR 200,")
    print(f"                  risk INR 850/trade, capital INR {CAPITAL:,.0f}, one position")
    print("                  at a time, expiry caps every hold.\n")

    print(f"  {'hold':>4} {'days':>5} {'trades':>7} {'held':>5} {'net':>10} {'exp':>9} "
          f"{'hit':>6} {'dd%':>7} {'open':>5}")
    results = {}
    for horizon in HORIZONS:
        r = backtest.run_backtest(sessions=sessions, max_hold_sessions=horizon, **base)
        results[horizon] = r
        m = r["metrics"]
        rows = r["trades"]
        held = sum(1 for t in rows if t["action"] == "HOLD")
        still_open = sum(1 for t in rows if t.get("exit_reason") == "open")
        exp = f"{m['net_expectancy']:,.2f}" if m["net_expectancy"] is not None else "-"
        hit = f"{m['hit_rate_pct']:.1f}%" if m["hit_rate_pct"] is not None else "-"
        print(f"  {horizon:>4} {m['trading_days']:>5} {m['closed_trades']:>7} "
              f"{held:>5} {m['net_pnl_inr']:>10,.0f} {exp:>9} {hit:>6} "
              f"{m['max_drawdown_pct']:>7.2f} {still_open:>5}")

    print("\nexit reason by horizon")
    reasons: dict[int, dict[str, int]] = {}
    for horizon, r in results.items():
        counts: dict[str, int] = {}
        for t in r["trades"]:
            if t.get("suggestion") == "TAKE" and t.get("exit_reason"):
                counts[t["exit_reason"]] = counts.get(t["exit_reason"], 0) + 1
        reasons[horizon] = counts
    keys = sorted({k for c in reasons.values() for k in c})
    print(f"  {'hold':>4} " + " ".join(f"{k:>14}" for k in keys))
    for horizon, counts in reasons.items():
        print(f"  {horizon:>4} " + " ".join(f"{counts.get(k, 0):>14}" for k in keys))

    print("\ndiff against the rejected daily hold (horizon 1)")
    base_m = results[1]["metrics"]
    base_exp = base_m["net_expectancy"]
    for horizon in HORIZONS[1:]:
        m = results[horizon]["metrics"]
        if m["net_expectancy"] is None or base_exp is None:
            continue
        delta = m["net_expectancy"] - base_exp
        print(f"  hold {horizon:>2}  expectancy {delta:+9,.2f} per trade"
              f"   net {m['net_pnl_inr'] - base_m['net_pnl_inr']:+10,.0f}"
              f"   trades {m['closed_trades'] - base_m['closed_trades']:+4}")

    print("\nThis window has been seen. Phase 3 was read off the same 865 sessions,")
    print("so no row here is a test of anything: picking the best horizon from this")
    print("table and reporting it as an improvement would be fitting a parameter to")
    print("the data that judges it. It says only which horizon is worth carrying")
    print("forward to counted forward paper trading.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
