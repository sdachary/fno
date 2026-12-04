"""Run one paper research cycle (wiring-only CLI).

`--fixture` uses deterministic FAKE metrics to prove the loop closes end to end.
It is never research evidence. The real runner is bound to `fno.backtest`, but
needs the session archive and owner-set config that are still open in G4/G9, so
without `--fixture` this command fails closed with a reason instead of silently
giving the fixture numbers a research meaning.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from fno.cycle import run_cycle
from fno.experiments import RUNS_PATH
from fno.runner import fixture_runner
from fno.sensitivity import WEAKNESS_PATH
from fno.strategy import CONDITIONS_PATH, REGISTRY_PATH

FEEDBACK_PATH = Path("data/experiments/feedback.jsonl")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", action="store_true", help="offline fake runner (not evidence)")
    parser.add_argument("--strategies", type=Path, default=REGISTRY_PATH)
    parser.add_argument("--runs", type=Path, default=RUNS_PATH)
    parser.add_argument("--weakness", type=Path, default=WEAKNESS_PATH)
    parser.add_argument("--feedback", type=Path, default=FEEDBACK_PATH)
    parser.add_argument("--conditions", type=Path, default=CONDITIONS_PATH)
    parser.add_argument("--min-expectancy", type=float, required=True,
                        help="policy floor for net expectancy, supplied by the caller")
    parser.add_argument("--cycle-id")
    args = parser.parse_args()

    if not args.fixture:
        print("BLOCKED: real runner needs the session archive and owner config (G4/G9); "
              "pass --fixture only to verify loop wiring.")
        return 2

    result = run_cycle(
        fixture_runner,
        strategies_path=args.strategies,
        runs_path=args.runs,
        weakness_path=args.weakness,
        feedback_path=args.feedback,
        conditions_path=args.conditions,
        min_expectancy_inr=args.min_expectancy,
        cycle_id=args.cycle_id,
    )
    result["runner"] = "FIXTURE — not research evidence"
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
