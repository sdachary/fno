import tomllib
from math import isfinite
from pathlib import Path
from typing import Any

from fno.books import system_metrics


def apply_runtime_overrides(policy: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Apply runtime overrides (capital, loss cap) to a policy copy.

    Returns a new policy dict with overrides applied. Validates coherence.
    """
    import copy
    policy = copy.deepcopy(policy)

    # Capital override
    if "capital" in overrides:
        cap = float(overrides["capital"])
        if cap <= 0:
            raise ValueError("capital must be positive")
        policy.setdefault("capital", {})["paper_capital_inr"] = cap

    # Total loss cap override
    if "total_loss_cap" in overrides:
        tl_cap = float(overrides["total_loss_cap"])
        if tl_cap <= 0:
            raise ValueError("total_loss_cap must be positive")
        policy.setdefault("live", {})["default_total_loss_rupee_cap"] = tl_cap

    # Re-derive risk limits from new capital if risk percentages unchanged
    # (The percentages in policy.risk stay the same; rupee values scale automatically
    # when evaluate_paper computes them from capital.paper_capital_inr)

    return policy


def load_policy(path: str | Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        return tomllib.load(f)


def validate_policy(policy: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons: list[str] = []

    try:
        mode = policy["mode"]
        if mode["status"] != "paper":
            reasons.append(f"mode is {mode['status']}, expected paper")
        if mode["live_trading"] is not False:
            reasons.append("live_trading must be false in paper mode")
        if mode["order_placement"] is not False:
            reasons.append("order_placement must be false in paper mode")
        if mode["missing_data_action"] != "NO_TRADE":
            reasons.append("missing_data_action must be NO_TRADE")

        instruments = policy["instruments"]
        if instruments["underlyings"] != ["Nifty", "BankNifty"]:
            reasons.append("underlyings must be exactly Nifty and BankNifty")
        if instruments["types"] != ["call", "put"]:
            reasons.append("types must be exactly call and put")
        if instruments["direction"] != "long":
            reasons.append("direction must be long")

        evidence = policy["evidence"]
        if not isinstance(evidence["min_trading_days"], int) or isinstance(
            evidence["min_trading_days"], bool
        ) or evidence["min_trading_days"] < 50:
            reasons.append("minimum trading days must be an integer of at least 50")
        if not isinstance(evidence["min_closed_trades"], int) or isinstance(
            evidence["min_closed_trades"], bool
        ) or evidence["min_closed_trades"] < 30:
            reasons.append("minimum closed trades must be an integer of at least 30")

        expectancy = policy["expectancy"]
        if expectancy["net_min_inr"] != 0.0:
            reasons.append("net minimum expectancy must be INR 0")
        if expectancy["net_strictly_greater_than"] is not True:
            reasons.append("net_strictly_greater_than must be true")

        capital = policy["capital"]
        if (
            isinstance(capital["paper_capital_inr"], bool)
            or not isinstance(capital["paper_capital_inr"], (int, float))
            or not isfinite(capital["paper_capital_inr"])
            or capital["paper_capital_inr"] <= 0
        ):
            reasons.append("paper_capital_inr must be a positive finite number")

        # allow_runtime_override is optional; if present, must be boolean
        if "allow_runtime_override" in capital:
            if not isinstance(capital["allow_runtime_override"], bool):
                reasons.append("capital.allow_runtime_override must be boolean")

        risk = policy["risk"]
        if not 0 <= risk["max_paper_drawdown_pct"] <= 10.0:
            reasons.append("maximum paper drawdown must be between 0 and 10 percent")
        if not 0 <= risk["max_risk_per_trade_pct"] <= 0.85:
            reasons.append("maximum risk per trade must be between 0 and 0.85 percent")
        if not 0 <= risk["max_daily_loss_stop_pct"] <= 2.55:
            reasons.append("maximum daily loss stop must be between 0 and 2.55 percent")

        # The three limits describe one position size, so they must stay tied to
        # each other. Raising per-trade risk without raising the daily stop and
        # drawdown silently shrinks how many losses each one can absorb: at 2%
        # per trade a 2% daily stop is a single loss and a 10% drawdown is five,
        # so an ordinary losing streak fails the run for bad luck. These floors
        # are the loss counts the limits must tolerate.
        # The epsilon matters because these ratios are not exact in binary
        # floating point: 2.4/0.8 is 2.9999999999999996, so an exact comparison
        # rejects a set that is exactly 3. 2.55/0.85 happens to land on 3.0
        # exactly, but the next ratio will not be so lucky.
        # ponytail: 3 daily losses and 10 drawdown losses are heuristic floors;
        # if real loss-run statistics justify different counts, change the ratios.
        if risk["max_risk_per_trade_pct"] > 0:
            losses_in_daily = (
                risk["max_daily_loss_stop_pct"] / risk["max_risk_per_trade_pct"]
            )
            losses_in_drawdown = (
                risk["max_paper_drawdown_pct"] / risk["max_risk_per_trade_pct"]
            )
            if losses_in_daily < 3 - 1e-9:
                reasons.append(
                    f"daily loss stop absorbs only {losses_in_daily:.1f} losses at "
                    f"{risk['max_risk_per_trade_pct']}% risk per trade, needs at "
                    "least 3"
                )
            if losses_in_drawdown < 10 - 1e-9:
                reasons.append(
                    f"drawdown limit absorbs only {losses_in_drawdown:.1f} losses at "
                    f"{risk['max_risk_per_trade_pct']}% risk per trade, needs at "
                    "least 10"
                )


        reliability = policy["reliability"]
        if not 0 < reliability["max_missed_or_failed_runs_pct"] <= 2.0:
            reasons.append("maximum missed or failed runs must be between 0 and 2 percent")
        if reliability["max_rule_violations"] != 0:
            reasons.append("zero rule violations required")

        discretionary = policy["discretionary"]
        if not 0 <= discretionary["max_added_trade_rate_pct"] <= 100.0:
            reasons.append("maximum added-trade rate must be between 0 and 100 percent")

        if policy["regimes"]["required"] != ["up", "down", "sideways"]:
            reasons.append("required regimes must be up, down, and sideways")

        baseline = policy["baseline"]
        if baseline["model_must_beat_rules_only_after_costs"] is not True:
            reasons.append("model_must_beat_rules_only_after_costs must be true")
        if baseline["rules_only_remains_candidate_if_no_model_beats"] is not True:
            reasons.append("rules_only_remains_candidate_if_no_model_beats must be true")

        live = policy["live"]
        if live["owner_approval_required"] is not True:
            reasons.append("live.owner_approval_required must remain true")
        if live["missing_cap_makes_live_approval_fail_closed"] is not True:
            reasons.append(
                "live.missing_cap_makes_live_approval_fail_closed must remain true"
            )
        live_cap = live.get("default_total_loss_rupee_cap")
        if live_cap is not None and (
            isinstance(live_cap, bool)
            or (isinstance(live_cap, float) and not isfinite(live_cap))
            or live_cap <= 0
        ):
            reasons.append("live.default_total_loss_rupee_cap must be positive")
        elif live_cap is not None:
            # The absolute cap and the percentage limits describe the same money,
            # so an incoherent pair is refused rather than reported. A cap at or
            # below one day's stop makes the daily stop unreachable: the cap
            # would always breach first, so the daily circuit breaker could never
            # do its job. A cap at or below one trade's risk means a single
            # ordinary loss breaches it, which is a stop, not a backstop.
            base = capital["paper_capital_inr"]
            daily_stop_inr = base * risk["max_daily_loss_stop_pct"] / 100
            per_trade_inr = base * risk["max_risk_per_trade_pct"] / 100
            if live_cap <= daily_stop_inr:
                reasons.append(
                    f"live cap {live_cap} must exceed the daily loss stop "
                    f"{daily_stop_inr}, otherwise the daily stop is unreachable"
                )
            if live_cap <= per_trade_inr:
                reasons.append(
                    f"live cap {live_cap} must exceed per-trade risk {per_trade_inr}, "
                    "otherwise one ordinary losing trade breaches it"
                )
            if live_cap <= base * risk["max_paper_drawdown_pct"] / 100:
                reasons.append(
                    f"live cap {live_cap} must exceed the drawdown limit "
                    f"{base * risk['max_paper_drawdown_pct'] / 100}, otherwise the "
                    "kill switch fires before the gates would already have failed"
                )

        # allow_runtime_override is optional; if present, must be boolean
        if "allow_runtime_override" in live:
            if not isinstance(live["allow_runtime_override"], bool):
                reasons.append("live.allow_runtime_override must be boolean")
    except (KeyError, TypeError) as error:
        return False, [f"missing or invalid policy field: {error}"]

    return not reasons, reasons


def evaluate_paper(
    policy: dict[str, Any],
    trading_days: int,
    closed_trades: int,
    net_expectancy: float,
    drawdown_pct: float,
    daily_loss_pct: float,
    risk_per_trade_pct: float,
    failed_run_pct: float,
    rule_violations: int,
    regime_results: dict[str, bool],
    rules_only_expectancy: float | None = None,
    model_expectancy: float | None = None,
) -> tuple[bool, list[str]]:
    policy_ok, policy_reasons = validate_policy(policy)
    if not policy_ok:
        return False, [f"invalid policy: {reason}" for reason in policy_reasons]

    invalid_metrics: list[str] = []
    for name, value in {
        "trading_days": trading_days,
        "closed_trades": closed_trades,
        "rule_violations": rule_violations,
    }.items():
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            invalid_metrics.append(f"{name} must be a non-negative integer")

    for name, value in {
        "net_expectancy": net_expectancy,
        "drawdown_pct": drawdown_pct,
        "daily_loss_pct": daily_loss_pct,
        "risk_per_trade_pct": risk_per_trade_pct,
        "failed_run_pct": failed_run_pct,
        "rules_only_expectancy": rules_only_expectancy,
        "model_expectancy": model_expectancy,
    }.items():
        if value is not None and (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or (isinstance(value, float) and not isfinite(value))
        ):
            invalid_metrics.append(f"{name} must be finite")

    for name, value in {
        "drawdown_pct": drawdown_pct,
        "daily_loss_pct": daily_loss_pct,
        "risk_per_trade_pct": risk_per_trade_pct,
        "failed_run_pct": failed_run_pct,
    }.items():
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and (not isinstance(value, float) or isfinite(value))
            and (value < 0 or value > 100)
        ):
            invalid_metrics.append(f"{name} must be between 0 and 100")

    required_regimes = set(policy["regimes"]["required"])
    if not isinstance(regime_results, dict):
        invalid_metrics.append("regime_results must be a dictionary")
    else:
        missing_regimes = required_regimes - set(regime_results)
        unexpected_regimes = set(regime_results) - required_regimes
        if missing_regimes:
            invalid_metrics.append(
                f"missing required regimes: {sorted(missing_regimes, key=str)}"
            )
        if unexpected_regimes:
            invalid_metrics.append(
                f"unexpected regimes: {sorted(unexpected_regimes, key=str)}"
            )
        if not all(isinstance(passed, bool) for passed in regime_results.values()):
            invalid_metrics.append("regime_results values must be booleans")

    if model_expectancy is not None and net_expectancy != model_expectancy:
        invalid_metrics.append("net_expectancy must match model_expectancy")
    if model_expectancy is None and rules_only_expectancy is not None:
        if net_expectancy != rules_only_expectancy:
            invalid_metrics.append("net_expectancy must match rules_only_expectancy")

    if invalid_metrics:
        return False, [f"invalid metric: {reason}" for reason in invalid_metrics]

    reasons: list[str] = []
    evidence = policy["evidence"]
    if trading_days < evidence["min_trading_days"]:
        reasons.append(
            f"trading days {trading_days} below minimum {evidence['min_trading_days']}"
        )
    if closed_trades < evidence["min_closed_trades"]:
        reasons.append(
            f"closed trades {closed_trades} below minimum {evidence['min_closed_trades']}"
        )

    expectancy = policy["expectancy"]
    if net_expectancy <= expectancy["net_min_inr"]:
        reasons.append(
            f"net expectancy {net_expectancy} must be strictly greater than "
            f"{expectancy['net_min_inr']}"
        )

    risk = policy["risk"]
    if drawdown_pct > risk["max_paper_drawdown_pct"]:
        reasons.append(
            f"drawdown {drawdown_pct}% exceeds maximum "
            f"{risk['max_paper_drawdown_pct']}%"
        )
    if daily_loss_pct > risk["max_daily_loss_stop_pct"]:
        reasons.append(
            f"daily loss {daily_loss_pct}% exceeds maximum "
            f"{risk['max_daily_loss_stop_pct']}%"
        )
    if risk_per_trade_pct > risk["max_risk_per_trade_pct"]:
        reasons.append(
            f"risk per trade {risk_per_trade_pct}% exceeds maximum "
            f"{risk['max_risk_per_trade_pct']}%"
        )

    reliability = policy["reliability"]
    if failed_run_pct >= reliability["max_missed_or_failed_runs_pct"]:
        reasons.append(
            f"failed run percentage {failed_run_pct}% must be below "
            f"{reliability['max_missed_or_failed_runs_pct']}%"
        )
    if rule_violations > reliability["max_rule_violations"]:
        reasons.append(
            f"rule violations {rule_violations} exceed maximum "
            f"{reliability['max_rule_violations']}"
        )

    failed_regimes = sorted(
        regime for regime in required_regimes if not regime_results[regime]
    )
    if failed_regimes:
        reasons.append(f"regimes failed paper gates: {failed_regimes}")

    if rules_only_expectancy is None:
        reasons.append("rules-only baseline expectancy is required")
    elif model_expectancy is not None and model_expectancy <= rules_only_expectancy:
        reasons.append(
            f"model expectancy {model_expectancy} must strictly exceed "
            f"rules-only baseline {rules_only_expectancy}"
        )

    return not reasons, reasons


def evaluate_paper_from_books(
    policy: dict[str, Any],
    trades: list[dict[str, Any]],
    *,
    drawdown_pct: float,
    daily_loss_pct: float,
    risk_per_trade_pct: float,
    failed_run_pct: float,
    rule_violations: int,
    regime_results: dict[str, bool],
    rules_only_expectancy: float | None = None,
    model_expectancy: float | None = None,
) -> tuple[bool, list[str]]:
    """Run the paper gate on a trade book rather than on pre-computed numbers.

    `evaluate_paper` takes its evidence as bare numbers, so a caller can hand it
    a blended expectancy and the two-book separation is quietly undone. The
    metrics that come from the book are therefore derived here and cannot be
    passed in at all; only the run-level facts that genuinely are not in the
    book are supplied by the caller.

    Discretionary rows are dropped by `system_metrics`, which is the point: the
    gate judges what the rules would have done.
    """
    metrics = system_metrics(trades)
    # A book with no closed system trades scores zero rather than None. Both are
    # rejected downstream, but zero produces the reasons that explain the
    # failure ("no closed trades", "expectancy not above zero") instead of a
    # complaint that the number is not finite.
    expectancy = metrics["net_expectancy"]
    return evaluate_paper(
        policy,
        trading_days=metrics["trading_days"],
        closed_trades=metrics["closed_trades"],
        net_expectancy=expectancy if expectancy is not None else 0.0,
        drawdown_pct=drawdown_pct,
        daily_loss_pct=daily_loss_pct,
        risk_per_trade_pct=risk_per_trade_pct,
        failed_run_pct=failed_run_pct,
        rule_violations=rule_violations,
        regime_results=regime_results,
        rules_only_expectancy=rules_only_expectancy,
        model_expectancy=model_expectancy,
    )


def evaluate_live_approval(policy: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons = ["live execution does not exist in this repository"]
    policy_ok, policy_reasons = validate_policy(policy)
    if not policy_ok:
        reasons.extend(f"invalid policy: {reason}" for reason in policy_reasons)
        return False, reasons

    mode = policy["mode"]
    if mode["status"] != "paper":
        reasons.append("paper-only repository cannot approve live trading")
    if mode["live_trading"] is not True:
        reasons.append("live_trading is not enabled")
    if mode["order_placement"] is not True:
        reasons.append("order_placement is not enabled")

    live = policy["live"]
    if live["default_total_loss_rupee_cap"] is None:
        reasons.append("no owner-approved total-loss rupee cap")
    if live["owner_approval_required"] is not True:
        reasons.append("owner approval not confirmed")

    return False, reasons


def check_missing_data() -> str:
    return "NO_TRADE"
