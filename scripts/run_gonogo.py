"""Phase 4 go/no-go over the archived NSE sessions (stateless CI script).

Builds labels from the fetched bhavcopy archive, fits the offline baseline on
an earlier split, evaluates it on the untouched later split, and stores the
result in Oracle config when credentials are available. Never publishes a trade
decision; answers only whether forward premium returns show any structure.
"""

from __future__ import annotations

import json
import pathlib
import random
import sys
import tomllib
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from fno import baseline, gonogo, labels, trading  # noqa: E402
import build_backtest_cache as cache  # noqa: E402


def permutation_p_value(
    predictions: list[float], outcomes: list[int], *, draws: int = 500, seed: int = 7
) -> float:
    """P-value for model Brier vs a base-rate control under shuffled outcomes."""
    if not outcomes:
        return 1.0
    base = sum(outcomes) / len(outcomes)
    observed = gonogo.compute_brier_score(predictions, outcomes) - gonogo.compute_brier_score(
        [base] * len(outcomes), outcomes
    )
    rng = random.Random(seed)
    wins = 0
    for _ in range(draws):
        shuffled = outcomes[:]
        rng.shuffle(shuffled)
        shuffled_base = sum(shuffled) / len(shuffled)
        delta = gonogo.compute_brier_score(predictions, shuffled) - gonogo.compute_brier_score(
            [shuffled_base] * len(shuffled), shuffled
        )
        if delta <= observed:
            wins += 1
    return wins / draws


def main(argv: list[str] | None = None) -> int:
    import argparse
    import pickle

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", action="store_true",
                        help="use the committed fixture (smoke test, not research evidence)")
    args = parser.parse_args(argv)

    policy = tomllib.loads((ROOT / "config/policy.toml").read_text())
    trading_cfg = trading.load_trading(ROOT / "config/trading.toml")
    if args.fixture:
        with (ROOT / "tests/fixtures/backtest_sessions.pkl").open("rb") as f:
            data = pickle.load(f)
    else:
        data = cache.build(ROOT / "data/nse")
    sessions = data["sessions"]
    capital = float(policy["capital"]["paper_capital_inr"])
    risk_inr = capital * float(policy["risk"]["max_risk_per_trade_pct"]) / 100.0
    # Research conditions: label every setup, do not apply the live flux gate.
    conditions = {
        "config_version": "gonogo-research-v1",
        "dte_min": trading.require(trading_cfg, "execution.dte_min"),
        "dte_max": trading.require(trading_cfg, "execution.dte_max"),
    }
    from fno.backtest import nifty_call_candidates
    diagnostics = {
        "sessions": len(sessions),
        "with_chain": sum(1 for s in sessions if nifty_call_candidates(s["rows"], s["date"])),
        "with_next_bar": sum(1 for s in sessions if s.get("next_rows")),
    }
    built = labels.build_labels(
        sessions=sessions, conditions=conditions, risk_inr=risk_inr,
        lot_timeline=data["lot_timeline"], capital_inr=capital,
        half_spread=0.5, slippage=float(trading.require(trading_cfg, "execution.slippage_inr")),
        stop_pct=float(trading.require(trading_cfg, "execution.stop_pct")),
        target_inr=float(trading.require(trading_cfg, "execution.target_inr")),
    )
    vectors = [v for entry in built if (v := baseline.vectorize(entry.get("features", {}))) is not None]
    usable = [entry for entry in built if baseline.vectorize(entry.get("features", {})) is not None]
    cut = int(len(usable) * 0.67)
    if cut < 10 or len(usable) - cut < 10:
        result: dict[str, Any] = {"state": "blocked", "reason": "insufficient_labels",
                                  "n_labels": len(usable), "diagnostics": diagnostics}
    else:
        outcomes = [1 if e["labels"]["h1"]["net_return_inr"] > 0 else 0
                    for e in usable[cut:]]
        model = baseline.LogisticBaseline.fit(vectors[:cut],
                                              [1 if e["labels"]["h1"]["net_return_inr"] > 0
                                               else 0 for e in usable[:cut]])
        predictions = [model.predict(v) for v in vectors[cut:]]
        verdict = gonogo.evaluate_go_no_go(usable[cut:], predictions=predictions)
        result = {
            "state": "ok", "n_labels": len(usable), "train": cut, "holdout": len(usable) - cut,
            "should_proceed": verdict.should_proceed, "brier_score": verdict.brier_score,
            "random_entry_brier": verdict.random_entry_brier,
            "p_value": permutation_p_value(predictions, outcomes),
            "reason": verdict.reason,
            "diagnostics": diagnostics,
        }

    print(json.dumps(result, indent=2, default=str))
    try:
        from fno import oracle
        oracle.put_config(oracle.connect(), "go_no_go", result)
        print("saved to Oracle config: go_no_go")
    except Exception as exc:
        print(f"not saved to Oracle: {exc}", file=sys.stderr)
    return 0 if result["state"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
