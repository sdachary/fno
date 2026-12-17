"""Read the real research evaluation from Oracle, not a green workflow.

Prints counts and Brier/reliability actually stored by research_pipeline.py,
and fails when the sealed test is absent or the label minimum was not met.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from datetime import date, datetime, timezone
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fno import oracle, research, trading  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", type=date.fromisoformat,
                        default=datetime.now(timezone.utc).date())
    parser.add_argument("--config", default=ROOT / "config/eval.toml", type=pathlib.Path)
    args = parser.parse_args(argv)

    minimum = research.eval_numbers(research.load_eval_config(str(args.config)))["min_labels"]
    conn = oracle.connect()
    rows = oracle.load_json(conn, "model_evaluation", where="session_date = :d",
                            params={"d": args.end.isoformat()})
    if not rows:
        print(f"VERIFY FAILED: no evaluation stored for {args.end}", file=sys.stderr)
        return 1
    result: dict[str, Any] = rows[-1]
    validation = result.get("validation_score") or {}
    frozen = result.get("frozen_test_score") or {}
    tev = (frozen.get("tev") or {})
    print(f"state: {result.get('state')}")
    print(f"window: {result.get('window')}")
    print(f"labels: {result.get('n_labels')}")
    print(f"train/validation/frozen_test: "
          f"{result.get('train')}/{result.get('validation')}/{result.get('frozen_test')}")
    print(f"reason: {result.get('reason')}")
    print(f"class balance: {result.get('class_balance')}")
    print(f"validation model: {validation.get('model')} brier: {validation.get('brier_score')}")
    print(f"frozen_test model: {frozen.get('model')} brier: {frozen.get('brier_score')}")
    print(f"frozen_test reliability bins: {len(frozen.get('reliability') or [])}")
    print(f"tev advisory state: {tev.get('state')}")
    print(f"tev frozen_test brier: {tev.get('brier_score')}")

    if result.get("state") not in ("ok", "blocked"):
        print(f"VERIFY FAILED: evaluation state is {result.get('state')}", file=sys.stderr)
        return 1
    if (result.get("n_labels") or 0) < minimum:
        print(f"VERIFY FAILED: {result.get('n_labels')} labels < {minimum}", file=sys.stderr)
        return 1
    if not frozen:
        print("VERIFY FAILED: no sealed frozen-test measurement", file=sys.stderr)
        return 1
    if result.get("state") == "blocked" and "single-class" not in str(result.get("reason", "")):
        print("VERIFY FAILED: blocked without an honest explanation", file=sys.stderr)
        return 1
    print("VERIFY OK: real labels, a sealed measurement and stored calibration")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
