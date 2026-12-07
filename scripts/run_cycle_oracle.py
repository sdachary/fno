"""Run one research cycle against Oracle audit tables (dispatch-friendly).

With --fixture it uses a committed fixture and a fake runner to prove the
Oracle storage path end to end. Without it, a real runner and fetched archive
are required; no candidate is invented when owner thresholds are unset.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import pickle
import sys
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from fno import cycle, oracle, oracle_cycle, runner, trading  # noqa: E402
import build_backtest_cache as cache  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", action="store_true",
                        help="committed fixture + fake runner; not research evidence")
    parser.add_argument("--cycle-id")
    args = parser.parse_args(argv)

    conn = oracle.connect()
    store = oracle_cycle.oracle_store(conn)
    policy = tomllib.loads((ROOT / "config/policy.toml").read_text())
    trading_cfg = trading.load_trading(ROOT / "config/trading.toml")
    conditions = tomllib.loads((ROOT / "config/conditions.toml").read_text())
    conditions.update({
        "dte_min": trading.require(trading_cfg, "execution.dte_min"),
        "dte_max": trading.require(trading_cfg, "execution.dte_max"),
    })
    risk_inr = (float(policy["capital"]["paper_capital_inr"])
                * float(policy["risk"]["max_risk_per_trade_pct"]) / 100.0)

    if args.fixture:
        with (ROOT / "tests/fixtures/backtest_sessions.pkl").open("rb") as f:
            sessions = pickle.load(f)["sessions"]
        experiment_runner = runner.fixture_runner
        candidates = [{"strategy_id": "fixture-cycle", "parameters": {"window": 1}}]
    else:
        built = cache.build(ROOT / "data/nse")
        sessions = built["sessions"]
        experiment_runner = runner.backtest_runner(
            sessions=sessions, conditions=conditions, risk_inr=risk_inr,
            lot_timeline=built["lot_timeline"],
            capital_inr=float(policy["capital"]["paper_capital_inr"]),
            defaults={
                "stop_pct": float(trading.require(trading_cfg, "execution.stop_pct")),
                "target_inr": float(trading.require(trading_cfg, "execution.target_inr")),
                "half_spread": 0.5,
                "slippage": float(trading.require(trading_cfg, "execution.slippage_inr")),
                "symbol": "NIFTY", "min_volume": trading.require(trading_cfg, "execution.min_volume"),
            },
        )
        candidates = []

    from fno.strategy import Strategy
    for candidate in candidates:
        if not any(s.strategy_id == candidate["strategy_id"] for s in store.load_strategies()):
            store.register(Strategy(
                strategy_id=candidate["strategy_id"],
                indicator_names=("trend", "rsi"),
                parameters=candidate["parameters"],
                config_version="fixture-v1" if args.fixture else "research-v1",
            ))

    if not store.load_strategies():
        print(json.dumps({"state": "blocked", "reason": "no_candidates",
                          "detail": "set owner thresholds in config/research.toml"}))
        return 2

    result = cycle.run_cycle(
        experiment_runner, store=store, min_expectancy_inr=0.0,
        cycle_id=args.cycle_id or "oracle-cycle",
    )
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
