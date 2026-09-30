"""Run the Phase 3 rules-only backtest and print the report.

Usage:
    PYTHONPATH=src python scripts/run_backtest.py

Reads the cached archive via `build_backtest_cache`. Every assumption the result
depends on is printed next to the result, because a backtest number without its
assumptions is a number nobody can check.
"""

import pathlib
import sys
import tomllib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[0]))

from fno import backtest  # noqa: E402

import build_backtest_cache as cache_builder  # noqa: E402

CAPITAL = 100000.0
SPREADS = (0.5, 1.0, 2.0, 3.0, 5.0)


def main() -> int:
    root = pathlib.Path(__file__).resolve().parents[1]
    conditions = tomllib.loads((root / "config/conditions.toml").read_text())
    data = cache_builder.load()

    base = dict(
        conditions=conditions,
        risk_inr=850.0,
        lot_timeline=data["lot_timeline"],
        capital_inr=CAPITAL,
        slippage=0.5,
        stop_pct=0.03,
        target_inr=200.0,
    )

    print(f"config            {conditions['config_version']}")
    print(f"sessions          {len(data['sessions'])}"
          f"  ({data['sessions'][0]['date']} .. {data['sessions'][-1]['date']})")
    print("assumptions       half-spread is required (no bid/ask in archive);")
    print(f"                  slippage 0.5, stop 3% of entry, target INR 200")
    print(f"                  risk INR 850/trade, capital INR {CAPITAL:,.0f}\n")

    full = backtest.run_backtest(sessions=data["sessions"], half_spread=1.0, **base)
    m = full["metrics"]
    print("whole window (half-spread 1.0)")
    print(f"  trading days    {m['trading_days']}")
    print(f"  closed trades   {m['closed_trades']}")
    print(f"  net P&L         INR {m['net_pnl_inr']:,.2f}")
    print(f"  expectancy      INR {m['net_expectancy']:,.2f}" if m["net_expectancy"] is not None else "  expectancy      n/a")
    print(f"  hit rate        {m['hit_rate_pct']:.1f}%" if m["hit_rate_pct"] is not None else "  hit rate        n/a")
    print(f"  max drawdown    {m['max_drawdown_pct']:.2f}%")
    print(f"  worst streak    {m['worst_losing_streak']}")
    print(f"  charges         INR {m['total_costs_inr']:,.2f}\n")

    exits: dict[str, int] = {}
    for t in full["trades"]:
        if t["action"] == "TAKE":
            exits[t["exit_reason"]] = exits.get(t["exit_reason"], 0) + 1
    print(f"exits             {exits}")

    print("\nrefusals (sessions refused / candidates rejected)")
    for reason, count in sorted(full["refusals"].items(), key=lambda kv: -kv[1]):
        cands = full["refusal_candidates"].get(reason)
        tail = f" / {cands} candidates" if cands else ""
        print(f"  {reason:28} {count:5}{tail}")

    print("\nfrozen windows (half-spread 1.0)")
    print(f"  {'window':11} {'days':>5} {'trades':>7} {'net':>10} {'exp':>9} {'hit':>6} {'dd%':>6}")
    for name, (start, end) in backtest.SPLIT.items():
        subset = [s for s in data["sessions"] if start <= s["date"].isoformat() <= end]
        wm = backtest.run_backtest(sessions=subset, half_spread=1.0, **base)["metrics"]
        hit = f"{wm['hit_rate_pct']:.0f}%" if wm["hit_rate_pct"] is not None else "-"
        exp = f"{wm['net_expectancy']:,.1f}" if wm["net_expectancy"] is not None else "-"
        print(f"  {name:11} {wm['trading_days']:5} {wm['closed_trades']:7} "
              f"{wm['net_pnl_inr']:10,.0f} {exp:>9} {hit:>6} {wm['max_drawdown_pct']:6.2f}")

    print("\nspread sensitivity (does the sign survive the assumption?)")
    print(f"  {'spread':>7} {'trades':>7} {'net':>10} {'exp':>9}")
    for row in backtest.sweep_spread(
        sessions=data["sessions"], spreads=SPREADS, **base
    ):
        exp = f"{row['net_expectancy']:,.1f}" if row["net_expectancy"] is not None else "-"
        print(f"  {row['half_spread']:7.1f} {row['closed_trades']:7} "
              f"{row['net_pnl_inr']:10,.0f} {exp:>9}")

    print("\ncontrols")
    for seed in (7, 42):
        r = backtest.random_baseline(
            sessions=data["sessions"], count=100, seed=seed, half_spread=1.0, **base
        )
        exp = f"{r['net_expectancy']:,.1f}" if r["net_expectancy"] is not None else "-"
        print(f"  random entry seed {seed:3}  100 draws  trades {r['closed_trades']:3}  "
              f"net {r['net_pnl_inr']:9,.0f}  exp {exp:>9}")
    lo = backtest.SPLIT["train"][0]
    hi = backtest.SPLIT["test"][1]
    b = backtest.buy_and_hold(data["bars"], CAPITAL, start=lo, end=hi)
    print(f"  buy and hold {b['start']}..{b['end']}  "
          f"index {b['index_return_pct']:+.1f}%  INR {b['net_pnl_inr']:,.0f}")

    print("\nthe random-entry control keeps sizing and the exit rules and drops only the")
    print("gate. Its expectancy is the honest comparison for the gate's contribution.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
