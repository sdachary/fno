import unittest
from pathlib import Path

from fno.contract import max_affordable_premium
from fno.guardrails import (
    check_missing_data,
    evaluate_live_approval,
    evaluate_paper,
    evaluate_paper_from_books,
    load_policy,
    validate_policy,
)

POLICY_PATH = Path(__file__).resolve().parent.parent / "config" / "policy.toml"


class TestPolicySizeIsWhatTheContractSelectorBuys(unittest.TestCase):
    """The risk limit and the selector must describe the same trade.

    `policy.toml` states a percentage and the selector takes rupees, so nothing
    in the code connects them. The two can drift apart silently - the policy
    would still validate and the selector would still work, while the page
    would quote a risk nobody is actually authorising.
    """

    def test_the_shipped_policy_validates(self):
        ok, reasons = validate_policy(load_policy(POLICY_PATH))
        self.assertTrue(ok, reasons)

    def test_the_policy_risk_is_what_the_selector_bounds_the_premium_by(self):
        policy = load_policy(POLICY_PATH)
        risk_inr = policy["capital"]["paper_capital_inr"] * policy["risk"]["max_risk_per_trade_pct"] / 100
        self.assertAlmostEqual(risk_inr, 850.0)
        premium = max_affordable_premium(risk_inr, 25, slippage=0.5)
        # The premium one can actually buy at the current NIFTY lot, with
        # slippage charged. This is the number the docs have to quote, and it is
        # lower than the zero-slippage figure because slippage is a real cost.
        self.assertAlmostEqual(premium, 31.53, places=2)
        # One paisa more than the affordable premium must breach the limit, so
        # the two figures are consistent rather than merely close.
        from fno.ledger import settle

        over = settle(entry_ask=premium + 0.01, exit_bid=premium + 0.01, lot=25, slippage=0.5)
        self.assertGreater(over["max_loss_inr"], risk_inr)


class TestGuardrails(unittest.TestCase):

    def _policy(self, overrides=None):
        import copy
        base = {
            "mode": {"status": "paper", "live_trading": False, "order_placement": False, "missing_data_action": "NO_TRADE"},
            "instruments": {"underlyings": ["Nifty", "BankNifty"], "types": ["call", "put"], "direction": "long"},
            "evidence": {"min_trading_days": 50, "min_closed_trades": 30},
            "expectancy": {"net_min_inr": 0.0, "net_strictly_greater_than": True},
            "capital": {"paper_capital_inr": 100000.0},
            "risk": {"max_paper_drawdown_pct": 10.0, "max_risk_per_trade_pct": 0.85, "max_daily_loss_stop_pct": 2.55},
            "reliability": {"max_missed_or_failed_runs_pct": 2.0, "max_rule_violations": 0},
            "discretionary": {"max_added_trade_rate_pct": 10.0},
            "regimes": {"required": ["up", "down", "sideways"]},
            "baseline": {"model_must_beat_rules_only_after_costs": True, "rules_only_remains_candidate_if_no_model_beats": True},
            "live": {"default_total_loss_rupee_cap": None, "owner_approval_required": True, "missing_cap_makes_live_approval_fail_closed": True},
        }
        if overrides:
            self._deep_update(base, overrides)
        return base

    def _deep_update(self, d, overrides):
        for k, v in overrides.items():
            if isinstance(v, dict) and isinstance(d.get(k), dict):
                self._deep_update(d[k], v)
            else:
                d[k] = v

    def test_policy_load(self):
        policy = load_policy(Path(__file__).parents[1] / "config" / "policy.toml")
        self.assertIn("mode", policy)
        self.assertEqual(policy["mode"]["status"], "paper")
        ok, reasons = validate_policy(policy)
        self.assertTrue(ok, reasons)

    def test_valid_config(self):
        policy = self._policy()
        ok, reasons = validate_policy(policy)
        self.assertTrue(ok)
        self.assertEqual(reasons, [])

    def test_malformed_policy_fails_without_raising(self):
        ok, reasons = validate_policy({})
        self.assertFalse(ok)
        self.assertTrue(any("missing or invalid" in reason for reason in reasons))

    def test_non_integer_evidence_fails(self):
        policy = self._policy(overrides={"evidence": {"min_trading_days": float("nan")}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("trading days" in reason for reason in reasons))

    def test_live_policy_invariants_enforced(self):
        policy = self._policy(overrides={"live": {"owner_approval_required": False}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("owner_approval_required" in reason for reason in reasons))

        policy = self._policy(overrides={"live": {"missing_cap_makes_live_approval_fail_closed": False}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("missing_cap_makes_live_approval_fail_closed" in reason for reason in reasons))

    def test_evaluator_rejects_invalid_policy(self):
        policy = self._policy(overrides={"mode": {"missing_data_action": "TRADE"}})
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=15.0,
            drawdown_pct=5.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": True},
            rules_only_expectancy=15.0,
            model_expectancy=None,
        )
        self.assertFalse(ok)
        self.assertTrue(any("invalid policy" in reason for reason in reasons))

    def test_invalid_metric_values_fail(self):
        policy = self._policy()
        cases = (
            {"drawdown_pct": -1.0},
            {"drawdown_pct": float("nan")},
            {"failed_run_pct": -1.0},
            {"failed_run_pct": 101.0},
            {"failed_run_pct": float("inf")},
        )
        for override in cases:
            with self.subTest(override=override):
                metrics = {
                    "trading_days": 60,
                    "closed_trades": 40,
                    "net_expectancy": 15.0,
                    "drawdown_pct": 5.0,
                    "daily_loss_pct": 1.0,
                    "risk_per_trade_pct": 0.25,
                    "failed_run_pct": 1.0,
                    "rule_violations": 0,
                    "regime_results": {
                        "up": True,
                        "down": True,
                        "sideways": True,
                    },
                    "rules_only_expectancy": 15.0,
                    "model_expectancy": None,
                }
                metrics.update(override)
                ok, reasons = evaluate_paper(policy, **metrics)
                self.assertFalse(ok)
                self.assertTrue(any("invalid metric" in reason for reason in reasons))

    def test_invalid_instruments(self):
        policy = self._policy(overrides={
            "instruments": {"underlyings": ["Nifty"], "types": ["call", "put"], "direction": "long"},
        })
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("underlyings" in r for r in reasons))

        policy = self._policy(overrides={
            "instruments": {"underlyings": ["Nifty", "BankNifty"], "types": ["call"], "direction": "long"},
        })
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("types" in r for r in reasons))

        policy = self._policy(overrides={
            "instruments": {"underlyings": ["Nifty", "BankNifty"], "types": ["call", "put"], "direction": "short"},
        })
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("direction" in r for r in reasons))

    def test_missing_data_is_always_no_trade(self):
        self.assertEqual(check_missing_data(), "NO_TRADE")

    def test_passing_rules_only_result(self):
        policy = self._policy()
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=15.0,
            drawdown_pct=5.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": True},
            rules_only_expectancy=15.0,
            model_expectancy=None,
        )
        self.assertTrue(ok)
        self.assertEqual(reasons, [])

    def test_failing_drawdown(self):
        policy = self._policy()
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=15.0,
            drawdown_pct=30.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": True},
            rules_only_expectancy=15.0,
            model_expectancy=None,
        )
        self.assertFalse(ok)
        self.assertTrue(any("drawdown" in r for r in reasons))

    def test_observed_risk_limits_fail(self):
        policy = self._policy()
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=15.0,
            drawdown_pct=5.0,
            daily_loss_pct=6.1,
            risk_per_trade_pct=2.1,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": True},
            rules_only_expectancy=15.0,
            model_expectancy=None,
        )
        self.assertFalse(ok)
        self.assertTrue(any("daily loss" in reason for reason in reasons))
        self.assertTrue(any("risk per trade" in reason for reason in reasons))

    def test_failed_run_exactly_2_must_fail(self):
        policy = self._policy()
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=15.0,
            drawdown_pct=5.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=2.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": True},
            rules_only_expectancy=15.0,
            model_expectancy=None,
        )
        self.assertFalse(ok)
        self.assertTrue(any("failed run percentage" in r for r in reasons))

    def test_missing_regime_fails(self):
        policy = self._policy()
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=15.0,
            drawdown_pct=5.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True},
            rules_only_expectancy=15.0,
            model_expectancy=None,
        )
        self.assertFalse(ok)
        self.assertTrue(any("missing required regimes" in r for r in reasons))

    def test_failed_regime_fails(self):
        policy = self._policy()
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=15.0,
            drawdown_pct=5.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": False},
            rules_only_expectancy=15.0,
            model_expectancy=None,
        )
        self.assertFalse(ok)
        self.assertTrue(any("sideways" in reason for reason in reasons))

    def test_model_equal_to_baseline_fails(self):
        policy = self._policy()
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=15.0,
            drawdown_pct=5.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": True},
            rules_only_expectancy=15.0,
            model_expectancy=15.0,
        )
        self.assertFalse(ok)
        self.assertTrue(any("strictly exceed" in r for r in reasons))

    def test_model_above_baseline_passes(self):
        policy = self._policy()
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=20.0,
            drawdown_pct=5.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": True},
            rules_only_expectancy=15.0,
            model_expectancy=20.0,
        )
        self.assertTrue(ok)
        self.assertEqual(reasons, [])

    def test_model_net_expectancy_mismatch_fails(self):
        policy = self._policy()
        ok, reasons = evaluate_paper(
            policy,
            trading_days=60,
            closed_trades=40,
            net_expectancy=15.0,
            drawdown_pct=5.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": True},
            rules_only_expectancy=15.0,
            model_expectancy=20.0,
        )
        self.assertFalse(ok)
        self.assertTrue(any("must match model_expectancy" in reason for reason in reasons))

    def test_live_refusal_with_current_paper_config(self):
        policy = self._policy()
        ok, reasons = evaluate_live_approval(policy)
        self.assertFalse(ok)
        self.assertTrue(any("live execution does not exist" in r for r in reasons))

    def test_unconditional_live_refusal_even_if_flags_cap_look_enabled(self):
        policy = self._policy(overrides={
            "mode": {"status": "paper", "live_trading": True, "order_placement": True, "missing_data_action": "NO_TRADE"},
            "live": {"default_total_loss_rupee_cap": 50000.0, "owner_approval_required": True},
        })
        ok, reasons = evaluate_live_approval(policy)
        self.assertFalse(ok)
        self.assertTrue(any("live execution does not exist" in r for r in reasons))

    def test_missing_data_action_enforced_in_validate(self):
        policy = self._policy(overrides={"mode": {"missing_data_action": "TRADE"}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("missing_data_action" in r for r in reasons))

    def test_risk_limits_enforced_in_validate(self):
        policy = self._policy(overrides={"risk": {"max_paper_drawdown_pct": 26.0, "max_risk_per_trade_pct": 2.0, "max_daily_loss_stop_pct": 6.0}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("drawdown" in r for r in reasons))

        policy = self._policy(overrides={"risk": {"max_paper_drawdown_pct": 25.0, "max_risk_per_trade_pct": 2.1, "max_daily_loss_stop_pct": 6.0}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("risk per trade" in r for r in reasons))

        policy = self._policy(overrides={"risk": {"max_paper_drawdown_pct": 25.0, "max_risk_per_trade_pct": 2.0, "max_daily_loss_stop_pct": 6.1}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("daily loss stop" in r for r in reasons))

    def test_reliability_thresholds_enforced_in_validate(self):
        policy = self._policy(overrides={"reliability": {"max_missed_or_failed_runs_pct": 3.0, "max_rule_violations": 0}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("missed or failed runs" in r for r in reasons))

        policy = self._policy(overrides={"reliability": {"max_missed_or_failed_runs_pct": 1.0, "max_rule_violations": 1}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("rule violations" in r for r in reasons))

    def test_regimes_enforced_in_validate(self):
        policy = self._policy(overrides={"regimes": {"required": ["up", "down"]}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("regimes" in r for r in reasons))

    def test_override_cap_enforced_in_validate(self):
        policy = self._policy(overrides={"discretionary": {"max_added_trade_rate_pct": 140.0}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("added-trade rate" in r for r in reasons))

    def test_paper_capital_must_be_positive_finite(self):
        for bad in (0, -1, float("inf"), float("nan"), True):
            policy = self._policy(overrides={"capital": {"paper_capital_inr": bad}})
            ok, reasons = validate_policy(policy)
            self.assertFalse(ok, bad)
            self.assertTrue(any("paper_capital_inr" in r for r in reasons), bad)

    def test_live_cap_below_daily_stop_is_incoherent(self):
        # 100000 base, 2% daily stop = 2000. A cap at or below that would always
        # breach first, so the daily circuit breaker could never fire.
        policy = self._policy(
            overrides={"live": {"default_total_loss_rupee_cap": 2000.0}}
        )
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("daily stop is unreachable" in r for r in reasons))

    def test_live_cap_below_per_trade_risk_is_incoherent(self):
        policy = self._policy(
            overrides={"live": {"default_total_loss_rupee_cap": 500.0}}
        )
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("one ordinary losing trade" in r for r in reasons))

    def test_live_cap_below_drawdown_limit_is_incoherent(self):
        # 100000 base, 10% drawdown = 10000. A kill switch under the drawdown
        # limit fires before the gates would already have failed the run.
        policy = self._policy(
            overrides={"live": {"default_total_loss_rupee_cap": 9000.0}}
        )
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("before the gates" in r for r in reasons))

    def test_coherent_live_cap_passes(self):
        policy = self._policy(
            overrides={"live": {"default_total_loss_rupee_cap": 30000.0}}
        )
        ok, reasons = validate_policy(policy)
        self.assertTrue(ok, reasons)

    def test_unset_live_cap_stays_valid_but_fails_live_closed(self):
        # Absence is allowed (it is owner input) and must still block live.
        policy = self._policy()
        ok, _ = validate_policy(policy)
        self.assertTrue(ok)
        live_ok, live_reasons = evaluate_live_approval(policy)
        self.assertFalse(live_ok)
        self.assertTrue(any("no owner-approved total-loss" in r for r in live_reasons))

    def test_shipped_policy_file_validates(self):
        # Guards against the fixture drifting from config/policy.toml, which is
        # how the real config went untested while the fixture said otherwise.
        ok, reasons = validate_policy(load_policy(Path(__file__).resolve().parent.parent / "config" / "policy.toml"))
        self.assertTrue(ok, reasons)

    def test_shipped_policy_reads_total_loss_cap_without_keyerror(self):
        # evaluate_live_approval indexes default_total_loss_rupee_cap directly,
        # so a missing key used to raise KeyError instead of failing closed.
        ok, reasons = evaluate_live_approval(load_policy(Path(__file__).resolve().parent.parent / "config" / "policy.toml"))
        self.assertFalse(ok)
        self.assertIn("live execution does not exist in this repository", reasons)

    def test_limits_absorb_three_daily_losses_and_enough_drawdown(self):
        # Rupee sizing (850/2550/10000) is held near-fixed while capital
        # doubled, so the percentages fall to 0.85/2.55/10.
        # assertAlmostEqual, not assertEqual: these ratios are not exact in
        # binary floating point (2.4/0.8 was 2.9999999999999996).
        #
        # Raising per-trade risk to 0.85% cost the drawdown limit about 0.7 of
        # a loss of headroom - it absorbed 12.5 losses at 0.8% and absorbs 11.76
        # now. It stays well above the floor of 10 that validate_policy enforces,
        # which is the point worth pinning: the ratio is a real consequence of
        # the change, not a rounding detail.
        policy = self._policy()
        risk = policy["risk"]
        self.assertAlmostEqual(
            risk["max_daily_loss_stop_pct"] / risk["max_risk_per_trade_pct"], 3.0
        )
        self.assertAlmostEqual(
            risk["max_paper_drawdown_pct"] / risk["max_risk_per_trade_pct"], 11.764705882352942
        )
        self.assertGreaterEqual(
            risk["max_paper_drawdown_pct"] / risk["max_risk_per_trade_pct"], 10.0
        )

    def test_rupee_sizing_is_near_fixed_while_capital_doubled(self):
        # The point of the capital raise: a liquid lot costs INR 200-1,000
        # whatever the capital, so per-trade rupees must NOT scale with capital.
        # They are held deliberately near the Set B amounts; the 0.8 -> 0.85
        # move (800 -> 850) is an owner decision about position size, not a
        # consequence of capital.
        policy = self._policy()
        base = policy["capital"]["paper_capital_inr"]
        # assertAlmostEqual because the rupee amounts are exact in decimal but
        # not in binary floating point: 100000 * 2.55 / 100 is 2550.0 while
        # 0.0255 * 100000 is 2549.9999999999995.
        self.assertAlmostEqual(base * policy["risk"]["max_risk_per_trade_pct"] / 100, 850.0)
        self.assertAlmostEqual(base * policy["risk"]["max_daily_loss_stop_pct"] / 100, 2550.0)
        self.assertAlmostEqual(base * policy["risk"]["max_paper_drawdown_pct"] / 100, 10000.0)

    def test_raising_per_trade_risk_alone_would_shrink_the_daily_stop(self):
        # The guardrail that forced the daily stop to move with the per-trade
        # risk. 0.85% risk with a 2.4% daily stop absorbs only 2.8 losses, so an
        # ordinary two-and-a-bit-loss day would have halted one trade early.
        # Without this the set would validate but mean something different.
        policy = self._policy(
            overrides={"risk": {"max_risk_per_trade_pct": 0.85, "max_daily_loss_stop_pct": 2.4}}
        )
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("daily loss stop absorbs" in r for r in reasons), reasons)

    def test_exact_three_loss_daily_stop_is_not_rejected_by_float_error(self):
        policy = self._policy(
            overrides={"risk": {"max_risk_per_trade_pct": 0.8, "max_daily_loss_stop_pct": 2.4}}
        )
        ok, reasons = validate_policy(policy)
        self.assertTrue(ok, reasons)

    def test_daily_stop_too_tight_for_per_trade_risk(self):
        # The exact failure that produced Set B: 2% per trade left a 2% daily
        # stop, so one losing trade halted the day.
        policy = self._policy(
            overrides={"risk": {"max_risk_per_trade_pct": 2.0, "max_daily_loss_stop_pct": 2.0}}
        )
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("needs at least 3" in r for r in reasons))

    def test_drawdown_too_shallow_for_per_trade_risk(self):
        # 2% per trade with a 10% drawdown is only five losses deep.
        policy = self._policy(
            overrides={"risk": {"max_risk_per_trade_pct": 2.0, "max_paper_drawdown_pct": 10.0}}
        )
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("needs at least 10" in r for r in reasons))

    def test_cap_coherence_scales_with_paper_capital(self):
        # Halving the base to 50000 halves the rupee thresholds: the daily stop
        # becomes 1000 and the drawdown limit 5000, so a 6000 cap that was
        # coherent at 100000 is now below the drawdown limit, and a 900 cap is
        # below the daily stop.
        policy = self._policy(
            overrides={
                "capital": {"paper_capital_inr": 50000.0},
                "live": {"default_total_loss_rupee_cap": 4500.0},
            }
        )
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("before the gates" in r for r in reasons))

    def test_baseline_enforced_in_validate(self):
        policy = self._policy(overrides={"baseline": {"model_must_beat_rules_only_after_costs": False}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("model_must_beat_rules_only_after_costs" in r for r in reasons))

        policy = self._policy(overrides={"baseline": {"model_must_beat_rules_only_after_costs": True, "rules_only_remains_candidate_if_no_model_beats": False}})
        ok, reasons = validate_policy(policy)
        self.assertFalse(ok)
        self.assertTrue(any("rules_only_remains_candidate" in r for r in reasons))


class TestBookSeparation(unittest.TestCase):
    """The gate must judge the system book alone, and be unable to do otherwise."""

    def _policy(self):
        import copy
        return {
            "mode": {"status": "paper", "live_trading": False, "order_placement": False, "missing_data_action": "NO_TRADE"},
            "instruments": {"underlyings": ["Nifty", "BankNifty"], "types": ["call", "put"], "direction": "long"},
            "evidence": {"min_trading_days": 50, "min_closed_trades": 30},
            "expectancy": {"net_min_inr": 0.0, "net_strictly_greater_than": True},
            "capital": {"paper_capital_inr": 100000.0},
            "risk": {"max_paper_drawdown_pct": 10.0, "max_risk_per_trade_pct": 0.85, "max_daily_loss_stop_pct": 2.55},
            "reliability": {"max_missed_or_failed_runs_pct": 2.0, "max_rule_violations": 0},
            "discretionary": {"max_added_trade_rate_pct": 10.0},
            "regimes": {"required": ["up", "down", "sideways"]},
            "baseline": {"model_must_beat_rules_only_after_costs": True, "rules_only_remains_candidate_if_no_model_beats": True},
            "live": {"default_total_loss_rupee_cap": 30000.0, "owner_approval_required": True, "missing_cap_makes_live_approval_fail_closed": True},
        }

    def _run(self, trades, model=None, rules_only=None):
        # The gate cross-checks net_expectancy against the model, so the declared
        # model expectancy has to be the one the system book actually earned.
        return evaluate_paper_from_books(
            self._policy(),
            trades,
            drawdown_pct=5.0,
            daily_loss_pct=1.0,
            risk_per_trade_pct=0.25,
            failed_run_pct=1.0,
            rule_violations=0,
            regime_results={"up": True, "down": True, "sideways": True},
            rules_only_expectancy=rules_only,
            model_expectancy=model,
        )

    def _system(self, date, pnl):
        return {
            "date": date,
            "provenance": "system",
            "suggestion": "TAKE",
            "action": "TAKE",
            "contract": "NIFTY 19500 CE",
            "system_contract": "NIFTY 19500 CE",
            "net_pnl_inr": pnl,
            "config_version": "v1",
        }

    def _discretionary(self, date, pnl):
        return {
            "date": date,
            "provenance": "discretionary",
            "suggestion": "NO_TRADE",
            "action": "TAKE",
            "contract": "NIFTY 24000 CE",
            "system_contract": "NIFTY 19500 CE",
            "net_pnl_inr": pnl,
            "reason": "gut_call",
            "config_version": "v1",
        }

    def test_a_losing_system_book_stays_losing_however_gutsy_the_owner_is(self):
        # 60 days, 40 closed system trades, all losing. The gate must fail on
        # expectancy, and a discretionary winner must not rescue it.
        losing = [self._system(f"2026-01-{d:02d}", -10.0) for d in range(1, 41)]
        for d in range(41, 61):
            losing.append(self._system(f"2026-01-{d:02d}", -10.0))
        ok, reasons = self._run(losing, model=-10.0, rules_only=-20.0)
        self.assertFalse(ok)
        self.assertTrue(any("net expectancy" in r for r in reasons), reasons)

        gutsy = losing + [self._discretionary(f"2026-02-{d:02d}", 900.0) for d in range(1, 21)]
        ok_after, reasons_after = self._run(gutsy, model=-10.0, rules_only=-20.0)
        self.assertEqual(ok_after, ok)
        self.assertEqual(reasons_after, reasons)

    def test_discretionary_rows_do_not_inflate_the_sample_size(self):
        # Counting them would let a 20-trade sample pass a 30-trade minimum.
        trades = [self._system(f"2026-01-{d:02d}", 10.0) for d in range(1, 21)]
        trades += [self._discretionary(f"2026-02-{d:02d}", 500.0) for d in range(1, 31)]
        ok, reasons = self._run(trades, model=10.0, rules_only=5.0)
        self.assertFalse(ok)
        self.assertTrue(any("closed trades 20 below minimum 30" in r for r in reasons), reasons)

    def test_a_clean_system_book_passes(self):
        trades = [self._system(f"2026-01-{d:02d}", 25.0) for d in range(1, 61)]
        ok, reasons = self._run(trades, model=25.0, rules_only=20.0)
        self.assertTrue(ok, reasons)

    def test_an_empty_book_fails_with_reasons_that_explain_why(self):
        ok, reasons = self._run([], model=0.0, rules_only=0.0)
        self.assertFalse(ok)
        self.assertTrue(any("closed trades 0 below minimum" in r for r in reasons), reasons)
        self.assertTrue(any("trading days 0 below minimum" in r for r in reasons), reasons)


if __name__ == "__main__":
    unittest.main()