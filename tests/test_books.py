import unittest

from fno.books import (
    REASONS,
    divergence_summary,
    evaluate_config_segmentation,
    evaluate_discipline,
    system_book,
    system_metrics,
    validate_book,
)


def system(date, action, pnl, contract="NIFTY 19500 CE", config_version="v1", reason=None):
    return {
        "date": date,
        "provenance": "system",
        "suggestion": "TAKE",
        "action": action,
        "contract": contract,
        "system_contract": contract,
        "net_pnl_inr": pnl,
        "config_version": config_version,
        "reason": reason,
    }


def discretionary(date, suggestion, action, reason, pnl, config_version="v1"):
    return {
        "date": date,
        "provenance": "discretionary",
        "suggestion": suggestion,
        "action": action,
        "contract": "NIFTY 19600 CE",
        "system_contract": "NIFTY 19500 CE",
        "net_pnl_inr": pnl,
        "reason": reason,
        "config_version": config_version,
    }


class ValidationTest(unittest.TestCase):
    def test_valid_books_pass(self):
        book = [system("2026-09-01", "TAKE", 100.0), discretionary(
            "2026-09-02", "NO_TRADE", "TAKE", "gut_call", -50.0
        )]
        ok, reasons = validate_book(book)
        self.assertTrue(ok, reasons)

    def test_discretionary_without_reason_is_rejected(self):
        # The anti-excuse rule: an unexplained override is the row that most
        # needs explaining, so it must not be quietly kept.
        trade = discretionary("2026-09-02", "NO_TRADE", "TAKE", None, -50.0)
        trade["reason"] = ""
        ok, reasons = validate_book([trade])
        self.assertFalse(ok)
        self.assertIn("requires a reason code", reasons[0])

    def test_cannot_skip_a_no_trade_suggestion(self):
        ok, reasons = validate_book(
            [discretionary("2026-09-02", "NO_TRADE", "SKIP", "other", None)]
        )
        self.assertFalse(ok)
        self.assertIn("cannot skip a NO_TRADE", reasons[0])

    def test_unknown_reason_code_is_rejected(self):
        # A reason outside the closed set is worse than none: the tally skips
        # unknown codes, so the row would look explained in the record and
        # missing from the audit. Reject at the row instead.
        ok, reasons = validate_book(
            [discretionary("2026-09-02", "NO_TRADE", "TAKE", "because", 10.0)]
        )
        self.assertFalse(ok)
        self.assertIn("reason must be one of", reasons[0])

    def test_empty_reason_reads_as_missing_not_as_a_bad_code(self):
        trade = discretionary("2026-09-02", "NO_TRADE", "TAKE", None, -50.0)
        trade["reason"] = ""
        ok, reasons = validate_book([trade])
        self.assertFalse(ok)
        self.assertTrue(any("requires a reason code" in r for r in reasons), reasons)

    def test_system_skip_owes_a_reason(self):
        # A system row that was skipped is a divergence like any other, and it
        # is the one most likely to be logged without explanation.
        ok, reasons = validate_book([system("2026-09-01", "SKIP", None)])
        self.assertFalse(ok)
        self.assertIn("skipped trade requires a reason code", reasons[0])

    def test_system_repriced_contract_owes_a_reason(self):
        trade = system("2026-09-01", "TAKE", 10.0)
        trade["contract"] = "NIFTY 21000 CE"
        ok, reasons = validate_book([trade])
        self.assertFalse(ok)
        self.assertIn("different_contract trade requires a reason code", reasons[0])

    def test_agreeing_system_rows_need_no_reason(self):
        # Nothing to explain when the book did what the system said.
        ok, reasons = validate_book([system("2026-09-01", "TAKE", 10.0)])
        self.assertTrue(ok, reasons)
        aligned = system("2026-09-02", "NONE", None)
        aligned["suggestion"] = "NO_TRADE"
        ok, reasons = validate_book([aligned])
        self.assertTrue(ok, reasons)

    def test_non_finite_pnl_rejected(self):
        trade = system("2026-09-01", "TAKE", float("nan"))
        ok, reasons = validate_book([trade])
        self.assertFalse(ok)
        self.assertIn("finite", reasons[0])

    def test_one_bad_row_fails_the_whole_book(self):
        book = [system("2026-09-01", "TAKE", 10.0), {"date": "2026-09-02"}]
        with self.assertRaises(ValueError):
            system_book(book)


class SegregationTest(unittest.TestCase):
    def test_gate_metrics_ignore_discretionary_trades(self):
        # The whole point: a big losing manual trade must not drag down the
        # expectancy the gates judge.
        book = [
            system("2026-09-01", "TAKE", 100.0),
            system("2026-09-02", "TAKE", 200.0),
            discretionary("2026-09-03", "NO_TRADE", "TAKE", "gut_call", -5000.0),
        ]
        metrics = system_metrics(book)
        self.assertEqual(metrics["closed_trades"], 2)
        self.assertEqual(metrics["net_expectancy"], 150.0)
        self.assertEqual(metrics["net_pnl_inr"], 300.0)
        self.assertEqual(metrics["trading_days"], 2)

    def test_both_books_are_still_reported(self):
        book = [
            system("2026-09-01", "TAKE", 100.0),
            discretionary("2026-09-02", "NO_TRADE", "TAKE", "gut_call", -5000.0),
        ]
        summary = divergence_summary(book)
        self.assertEqual(summary["system_expectancy"], 100.0)
        self.assertEqual(summary["discretionary_expectancy"], -5000.0)

    def test_open_trade_is_not_counted_as_closed(self):
        metrics = system_metrics([system("2026-09-01", "TAKE", None)])
        self.assertEqual(metrics["closed_trades"], 0)
        self.assertIsNone(metrics["net_expectancy"])

    def test_empty_book_yields_no_expectancy(self):
        metrics = system_metrics([])
        self.assertIsNone(metrics["net_expectancy"])
        self.assertEqual(metrics["trading_days"], 0)


class DivergenceTest(unittest.TestCase):
    def test_all_five_categories_classify(self):
        book = [
            system("2026-09-01", "TAKE", 10.0),
            {
                **system("2026-09-02", "TAKE", 10.0),
                "contract": "NIFTY 21000 CE",
                "reason": "better_contract",
            },
            system("2026-09-03", "SKIP", None, reason="late_entry"),
            discretionary("2026-09-04", "NO_TRADE", "TAKE", "gut_call", -10.0),
            {
                "date": "2026-09-05",
                "provenance": "system",
                "suggestion": "NO_TRADE",
                "action": "NONE",
                "net_pnl_inr": None,
            },
        ]
        counts = divergence_summary(book)["counts"]
        self.assertEqual(counts["followed"], 1)
        self.assertEqual(counts["different_contract"], 1)
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(counts["added"], 1)
        self.assertEqual(counts["aligned_no_trade"], 1)

    def test_override_rate_counts_every_divergence(self):
        book = [
            system("2026-09-01", "TAKE", 10.0),
            system("2026-09-02", "SKIP", None, reason="late_entry"),
            discretionary("2026-09-03", "NO_TRADE", "TAKE", "gut_call", -10.0),
        ]
        # 1 followed, 2 overrides => 2/3
        self.assertAlmostEqual(divergence_summary(book)["override_rate_pct"], 200 / 3)

    def test_no_trade_alignment_is_not_an_override(self):
        book = [
            {
                "date": "2026-09-01",
                "provenance": "system",
                "suggestion": "NO_TRADE",
                "action": "NONE",
                "net_pnl_inr": None,
            }
        ]
        summary = divergence_summary(book)
        self.assertEqual(summary["override_rate_pct"], 0.0)
        ok, reasons = evaluate_discipline(summary, 0.0)
        self.assertTrue(ok, reasons)

    def test_reason_tally_covers_the_whole_closed_set(self):
        for reason in REASONS:
            book = [discretionary("2026-09-01", "NO_TRADE", "TAKE", reason, 1.0)]
            self.assertEqual(divergence_summary(book)["reasons"][reason], 1, reason)


class DisciplineTest(unittest.TestCase):
    def test_added_rate_over_cap_fails(self):
        summary = {"added_rate_pct": 20.0}
        ok, reasons = evaluate_discipline(summary, 10.0)
        self.assertFalse(ok)
        self.assertIn("exceeds maximum", reasons[0])

    def test_added_rate_under_cap_passes(self):
        ok, reasons = evaluate_discipline({"added_rate_pct": 5.0}, 10.0)
        self.assertTrue(ok, reasons)

    def test_honest_skips_are_never_capped(self):
        # The flaw that split the metric: a heavy skip rate is caution, not
        # misconduct, and capping it would push the owner to take setups they
        # distrust. A book that skips 40 of 45 signals must still pass.
        book = [
            system(f"2026-09-{day:02d}", "SKIP", None, reason="bad_setup")
            for day in range(1, 41)
        ]
        book += [system(f"2026-10-{day:02d}", "TAKE", 10.0) for day in range(1, 6)]
        summary = divergence_summary(book)
        self.assertEqual(summary["counts"]["skipped"], 40)
        self.assertGreater(summary["override_rate_pct"], 80.0)
        self.assertEqual(summary["added_rate_pct"], 0.0)
        ok, reasons = evaluate_discipline(summary, 0.0)
        self.assertTrue(ok, reasons)

    def test_added_rate_is_per_trading_day(self):
        # One added trade on a day the system stayed quiet is the whole problem
        # being measured, so the denominator is trading days, not decisions.
        book = [
            {
                "date": "2026-09-01",
                "provenance": "system",
                "suggestion": "NO_TRADE",
                "action": "NONE",
                "net_pnl_inr": None,
            },
            discretionary("2026-09-02", "NO_TRADE", "TAKE", "gut_call", -10.0),
        ]
        summary = divergence_summary(book)
        self.assertEqual(summary["trading_days"], 2)
        self.assertEqual(summary["added_rate_pct"], 50.0)

    def test_empty_book_passes(self):
        ok, reasons = evaluate_discipline(divergence_summary([]), 0.0)
        self.assertTrue(ok, reasons)


class ConfigSegmentationTest(unittest.TestCase):
    def test_single_version_passes(self):
        book = [system("2026-09-01", "TAKE", 1.0, config_version="v1")]
        ok, reasons = evaluate_config_segmentation(book)
        self.assertTrue(ok, reasons)

    def test_missing_version_is_tolerated_as_one(self):
        book = [system("2026-09-01", "TAKE", 1.0, config_version=None)]
        ok, _ = evaluate_config_segmentation(book)
        self.assertTrue(ok)

    def test_tuning_conditions_mid_window_is_refused(self):
        # This is the rule that makes "learn from my mistakes" safe: a config
        # change on the window being validated makes the result self-referencing.
        book = [
            system("2026-09-01", "TAKE", 1.0, config_version="v1"),
            system("2026-09-02", "TAKE", 1.0, config_version="v2"),
        ]
        ok, reasons = evaluate_config_segmentation(book)
        self.assertFalse(ok)
        self.assertIn("restart the window or report it segmented", reasons[0])


if __name__ == "__main__":
    unittest.main()
