import tomllib
from pathlib import Path
from typing import Any


def load_policy(path: str | Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        return tomllib.load(f)


def validate_policy(policy: dict[str, Any]) -> tuple[bool, list[str]]:
    ok = True
    reasons: list[str] = []

    mode = policy["mode"]
    if mode["status"] != "paper":
        ok = False
        reasons.append(f"mode is {mode['status']}, expected paper")
    if mode["live_trading"] is True:
        ok = False
        reasons.append("live_trading must be false in paper mode")
    if mode["order_placement"] is True:
        ok = False
        reasons.append("order_placement must be false in paper mode")
    if mode.get("missing_data_action") != "NO_TRADE":
        ok = False
        reasons.append("missing_data_action must be NO_TRADE")

    instruments = policy["instruments"]
    if instruments["underlyings"] != ["Nifty", "BankNifty"]:
        ok = False
        reasons.append("underlyings must be exactly Nifty and BankNifty")
    if instruments["types"] != ["call", "put"]:
        ok = False
        reasons.append("types must be exactly call and put")
    if instruments["direction"] != "long":
        ok = False
        reasons.append("direction must be long")

    evidence = policy["evidence"]
    if evidence["min_trading_days"] < 50:
        ok = False
        reasons.append("minimum trading days must be at least 50")
    if evidence["min_closed_trades"] < 30:
        ok = False
        reasons.append("minimum closed trades must be at least 30")

    expectancy = policy["expectancy"]
    if expectancy["net_strictly_greater_than"] is not True:
        ok = False
        reasons.append("net_strictly_greater_than must be true")

    risk = policy["risk"]
    if risk["max_paper_drawdown_pct"] > 10.0:
        ok = False
        reasons.append("maximum paper drawdown must be at most 10 percent")
    if risk["max_risk_per_trade_pct"] > 0.5:
        ok = False
        reasons.append("maximum risk per trade must be at most 0.5 percent")
    if risk["max_daily_loss_stop_pct"] > 2.0:
        ok = False
        reasons.append("maximum daily loss stop must be at most 2 percent")

    reliability = policy["reliability"]
    if reliability["max_missed_or_failed_runs_pct"] > 2.0:
        ok = False
        reasons.append("missed or failed runs must be below 2 percent")
    if reliability["max_rule_violations"] > 0:
        ok = False
        reasons.append("zero rule violations required")

    regimes = policy["regimes"]
    if regimes["required"] != ["up", "down", "sideways"]:
        ok = False
        reasons.append("required regimes must be up, down, and sideways")

    baseline = policy["baseline"]
    if baseline["model_must_beat_rules_only_after_costs"] is not True:
        ok = False
        reasons.append("model_must_beat_rules_only_after_costs must be true")
    if baseline["rules_only_remains_candidate_if_no_model_beats"] is not True:
        ok = False
        reasons.append("rules_only_remains_candidate_if_no_model_beats must be true")

    return ok, reasons


def evaluate_paper(
    policy: dict[str, Any],
    trading_days: int,
    closed_trades: int,
    net_expectancy: float,
    drawdown_pct: float,
    failed_run_pct: float,
    rule_violations: int,
    observed_regimes: list[str],
    rules_only_expectancy: float | None = None,
    model_expectancy: float | None = None,
) -> tuple[bool, list[str]]:
    ok = True
    reasons: list[str] = []

    evidence = policy["evidence"]
    if trading_days < evidence["min_trading_days"]:
        ok = False
        reasons.append(f"trading days {trading_days} below minimum {evidence['min_trading_days']}")
    if closed_trades < evidence["min_closed_trades"]:
        ok = False
        reasons.append(f"closed trades {closed_trades} below minimum {evidence['min_closed_trades']}")

    expectancy = policy["expectancy"]
    if expectancy["net_strictly_greater_than"]:
        if not (net_expectancy > expectancy["net_min_inr"]):
            ok = False
            reasons.append(f"net expectancy {net_expectancy} must be strictly greater than {expectancy['net_min_inr']}")
    else:
        if not (net_expectancy >= expectancy["net_min_inr"]):
            ok = False
            reasons.append(f"net expectancy {net_expectancy} must be at least {expectancy['net_min_inr']}")

    risk = policy["risk"]
    if drawdown_pct > risk["max_paper_drawdown_pct"]:
        ok = False
        reasons.append(f"drawdown {drawdown_pct}% exceeds maximum {risk['max_paper_drawdown_pct']}%")

    reliability = policy["reliability"]
    if failed_run_pct >= reliability["max_missed_or_failed_runs_pct"]:
        ok = False
        reasons.append(f"failed run percentage {failed_run_pct}% must be below {reliability['max_missed_or_failed_runs_pct']}%")
    if rule_violations > reliability["max_rule_violations"]:
        ok = False
        reasons.append(f"rule violations {rule_violations} exceed maximum {reliability['max_rule_violations']}")

    regimes = policy["regimes"]
    observed = set(observed_regimes)
    required = set(regimes["required"])
    missing = required - observed
    if missing:
        ok = False
        reasons.append(f"missing required regimes: {sorted(missing)}")

    baseline = policy["baseline"]
    if baseline["model_must_beat_rules_only_after_costs"]:
        if rules_only_expectancy is None:
            ok = False
            reasons.append("rules-only baseline expectancy is required")
        else:
            if model_expectancy is None:
                if not (rules_only_expectancy > expectancy["net_min_inr"]):
                    ok = False
                    reasons.append("rules-only expectancy must be strictly greater than the threshold")
            else:
                if model_expectancy > rules_only_expectancy:
                    pass
                else:
                    ok = False
                    reasons.append(f"model expectancy {model_expectancy} must strictly exceed rules-only baseline {rules_only_expectancy}")

    return ok, reasons


def evaluate_live_approval(policy: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons: list[str] = []

    mode = policy["mode"]
    if mode["status"] != "paper":
        reasons.append("live approval requires paper mode")
    if mode["live_trading"] is not True:
        reasons.append("live_trading is not enabled")
    if mode["order_placement"] is not True:
        reasons.append("order_placement is not enabled")

    live = policy["live"]
    if live.get("default_total_loss_rupee_cap") is None:
        reasons.append("no owner-approved total-loss rupee cap")
    if live.get("owner_approval_required") is not True:
        reasons.append("owner approval not confirmed")

    reasons.append("live execution does not exist in this repository")
    return False, reasons


def check_missing_data(policy: dict[str, Any]) -> str:
    return policy["mode"]["missing_data_action"]