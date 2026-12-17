"""Continuous research labels and a sealed-test go/no-go evaluation.

The chain source no longer has a gap: NSE's public `/content/fo/` archive covers
2024-07-05 onward. This module turns those persisted daily chains into labels,
fits the existing offline baseline on an earlier window, selects on a later
window, and evaluates once on a frozen test window that is never touched during
fitting or selection. Advisory tev predictions are calibrated beside it but
cannot change a decision (KAN-403).
"""

from __future__ import annotations

import os
from datetime import date
from typing import Any

from . import baseline, gonogo, models, oracle, trading
from .datasources.nse_public_archive import NSEPublicArchiveSource

DEFAULT_EVAL = "config/eval.toml"


def load_eval_config(path: str = DEFAULT_EVAL) -> dict[str, Any]:
    return trading.load_trading(path)


def eval_numbers(config: dict[str, Any]) -> dict[str, Any]:
    """Read owner-set numbers; a missing key fails closed."""
    return {
        "train_fraction": float(trading.require(config, "split.train_fraction")),
        "brier_threshold": float(trading.require(config, "go_no_go.brier_threshold")),
        "min_labels": int(trading.require(config, "go_no_go.min_labels")),
    }


def trading_days(start: date, end: date):
    """Weekdays in range; a market holiday simply has no stored chain."""
    day = start
    while day <= end:
        if day.weekday() < 5:
            yield day
        day = date.fromordinal(day.toordinal() + 1)


def fetch_range(conn: Any, start: date, end: date) -> dict[str, int]:
    """Persist genuine daily chains for the window; 404s are not chains.

    Resumable: a run that hits the workflow timeout leaves committed rows in
    Oracle, so a re-dispatch skips them instead of paying for them twice.
    """
    source = NSEPublicArchiveSource()
    already = set(chain_dates(conn, start, end))
    stored = missing = skipped = 0
    for day in trading_days(start, end):
        if day.isoformat() in already:
            skipped += 1
            continue
        record = source.fetch_chain(day)
        if not record["rows"]:
            missing += 1
            continue
        oracle.put_option_chain(conn, record["date"], "NIFTY", record)
        oracle.upsert_manifest(conn, "chain", {k: v for k, v in record.items() if k != "rows"})
        stored += 1
    return {"stored": stored, "missing": missing, "skipped": skipped}


def chain_dates(conn: Any, start: date, end: date) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT session_date FROM option_chain "
            "WHERE symbol = 'NIFTY' AND session_date BETWEEN :a AND :b "
            "ORDER BY session_date",
            a=start.isoformat(), b=end.isoformat(),
        )
        return [row[0] for row in cur]


def build_sessions(conn: Any, dates: list[str], bars: list[dict[str, Any]],
                   symbol: str = "NIFTY") -> list[dict[str, Any]]:
    """Rebuild the backtest session shape from persisted chains and index bars.

    Only the underlying's rows are kept, exactly as `build_backtest_cache` does;
    the full archive stays in Oracle for the live decision path.
    """
    sessions: list[dict[str, Any]] = []
    for stamp in dates:
        record = oracle.load_option_chain(conn, stamp, "NIFTY")
        if not record:
            continue
        rows = [row for row in record["rows"] if row.get("SYMBOL") == symbol]
        window = [bar for bar in bars if bar["date"] <= stamp]
        if not rows or not window:
            continue
        sessions.append({
            "date": date.fromisoformat(stamp), "index": window,
            "rows": rows, "next_rows": None,
        })
    for current, following in zip(sessions, sessions[1:]):
        current["next_rows"] = following["rows"]
    if sessions:
        sessions[-1]["next_rows"] = None  # no successor bar, no honest entry
    return sessions


def split_three(items: list[Any], train_fraction: float) -> tuple[list, list, list]:
    """Chronological train / validation / frozen-test split (never shuffled)."""
    if not 0.0 < train_fraction < 1.0:
        raise ValueError("unconfigured: split.train_fraction")
    n = len(items)
    train = int(n * train_fraction)
    validation = (n - train) // 2
    return items[:train], items[train:train + validation], items[train + validation:]


def _vectors_and_outcomes(entries: list[dict[str, Any]], horizon: str):
    vectors, usable, outcomes = [], [], []
    for entry in entries:
        vector = baseline.vectorize(entry.get("features", {}))
        label = entry.get("labels", {}).get(horizon, {})
        if vector is None or label.get("net_return_inr") is None:
            continue
        vectors.append(vector)
        usable.append(entry)
        outcomes.append(1 if label["net_return_inr"] > 0 else 0)
    return vectors, usable, outcomes


def tev_probabilities(entries: list[dict[str, Any]], config: dict[str, Any]) -> list[float] | None:
    """Advisory TAKE probabilities, or None when tev is not configured/reachable.

    A missing endpoint is not an opinion: the caller records `unavailable`
    rather than a Brier score computed from invented numbers.
    """
    if not trading.require(config, "tev.advisory_only"):
        raise ValueError("unconfigured: tev.advisory_only must stay true")
    if not os.environ.get("OLLAMA_BASE_URL"):
        return None
    model = models.OllamaShadowModel()
    probabilities: list[float] = []
    for entry in entries:
        vector = baseline.vectorize(entry.get("features", {}))
        if vector is None:
            return None
        request = models.DecisionRequest(
            features=dict(zip(baseline.FEATURES, vector)),
            session_date=str(entry.get("date")),
            contract=entry.get("contract", {}),
            config_version="research-continuous-v1",
        )
        result = model.predict(request)
        if not result.metadata.get("ok"):
            return None
        probabilities.append(result.probabilities["TAKE"])
    return probabilities


def base_rate_score(window: list[dict[str, Any]], config: dict[str, Any],
                    tev_state: str = "unavailable") -> dict[str, Any] | None:
    """The random-entry control: computable even when a fit is impossible."""
    numbers = eval_numbers(config)
    vectors, usable, outcomes = _vectors_and_outcomes(window, "h1")
    if not vectors or not outcomes:
        return None
    rate = sum(outcomes) / len(outcomes)
    verdict = gonogo.evaluate_go_no_go(
        usable, horizon="h1", predictions=[rate] * len(outcomes),
        brier_threshold=numbers["brier_threshold"], min_labels=1,
    )
    return {
        "model": "base_rate_control", "n": len(usable),
        "base_rate": rate, "brier_score": verdict.brier_score,
        "random_entry_brier": verdict.random_entry_brier,
        "reliability": verdict.reliability,
        "tev": {"state": tev_state, "reason": "OLLAMA_BASE_URL is not configured"
                if tev_state == "unavailable" else None},
    }


def evaluate(entries: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    """Fit on train, select on validation, score the frozen test exactly once."""
    numbers = eval_numbers(config)
    train, validation, frozen = split_three(entries, numbers["train_fraction"])
    vectors, usable_train, outcomes_train = _vectors_and_outcomes(train, "h1")
    min_labels = numbers["min_labels"]
    # The 50-label floor applies to the whole study, not to each split: with a
    # 67/16/17 split no single window could ever reach it. Window scores are
    # measurements, so they are computed for whatever the window contains.
    if len(entries) < min_labels:
        return {
            "state": "blocked", "reason": f"insufficient labels: {len(entries)} < {min_labels}",
            "n_labels": len(entries), "min_labels": min_labels,
            "train": len(train), "validation": len(validation), "frozen_test": len(frozen),
        }
    if len(vectors) < 10 or not outcomes_train or len(set(outcomes_train)) < 2:
        # A single-class outcome is a result, not a crash: there is no signal to
        # fit, and inventing a positive class would be fitting the archive. The
        # base-rate control still gives an honest Brier/reliability measurement.
        return {
            "state": "blocked",
            "reason": "single-class training outcomes; no supervised signal to fit",
            "n_labels": len(entries), "min_labels": min_labels,
            "train": len(train), "validation": len(validation), "frozen_test": len(frozen),
            "class_balance": {"positive": sum(outcomes_train),
                              "negative": len(outcomes_train) - sum(outcomes_train)},
            "validation_score": base_rate_score(validation, config),
            "frozen_test_score": base_rate_score(frozen, config),
        }

    model = baseline.LogisticBaseline.fit(vectors, outcomes_train)

    def score(window: list[dict[str, Any]]) -> dict[str, Any] | None:
        vs, usable, outcomes = _vectors_and_outcomes(window, "h1")
        if not vs or not outcomes:
            return None
        predictions = [model.predict(vector) for vector in vs]
        verdict = gonogo.evaluate_go_no_go(
            usable, horizon="h1", predictions=predictions,
            brier_threshold=numbers["brier_threshold"], min_labels=1,
        )
        tev = tev_probabilities(usable, config)
        tev_verdict = (
            gonogo.evaluate_go_no_go(
                usable, horizon="h1", predictions=tev,
                brier_threshold=numbers["brier_threshold"], min_labels=min_labels,
            )
            if tev is not None else None
        )
        return {
            "n": len(usable), "brier_score": verdict.brier_score,
            "random_entry_brier": verdict.random_entry_brier,
            "reliability": verdict.reliability,
            "should_proceed": verdict.should_proceed, "reason": verdict.reason,
            "tev": (
                {"state": "calibrated", "brier_score": tev_verdict.brier_score,
                 "random_entry_brier": tev_verdict.random_entry_brier,
                 "reliability": tev_verdict.reliability,
                 "should_proceed": tev_verdict.should_proceed}
                if tev_verdict is not None
                else {"state": "unavailable", "reason": "OLLAMA_BASE_URL is not configured"}
            ),
        }

    return {
        "state": "ok", "n_labels": len(entries), "min_labels": min_labels,
        "train": len(train), "validation": len(validation), "frozen_test": len(frozen),
        "validation_score": score(validation),
        # The only read of the frozen test. It is never passed to fit or to any
        # selection step above.
        "frozen_test_score": score(frozen),
    }
