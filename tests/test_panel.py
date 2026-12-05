import re
import tempfile
import unittest
from pathlib import Path

from fno.books import divergence_summary
from fno.panel import (
    contract_card, divergence_panel, ledger_card, model_comparison,
    render_panel_html, write_panel,
)

CAP = 10.0

# `width:` must not match the tail of `max-width:`, or a valid `60rem` reads as
# a missing unit.
_WIDTH = re.compile(r"(?<![-\w])width:\s*([0-9.]+)(%?)")


def _declared_widths(html):
    """Every CSS `width` in the document, as (value, unit) pairs."""
    return _WIDTH.findall(html)


def row(provenance, suggestion, action, date, reason=None, pnl=None, **extra):
    return {
        "provenance": provenance,
        "suggestion": suggestion,
        "action": action,
        "date": date,
        "reason": reason,
        "net_pnl_inr": pnl,
        **extra,
    }


def mixed():
    """A book with both books, all four divergence categories, and a breach."""
    return [
        row("system", "TAKE", "TAKE", "2026-09-01", pnl=400.0),
        row("system", "TAKE", "TAKE", "2026-09-02", pnl=-200.0),
        row("system", "TAKE", "SKIP", "2026-09-03", reason="gut_call"),
        row("system", "TAKE", "TAKE", "2026-09-04", reason="better_contract", pnl=300.0,
            system_contract="NIFTY 24000 CE", contract="NIFTY 24100 CE"),
        row("discretionary", "NO_TRADE", "TAKE", "2026-09-04", reason="gut_call", pnl=900.0),
        row("discretionary", "NO_TRADE", "TAKE", "2026-09-05", reason="late_entry", pnl=-400.0),
        row("system", "NO_TRADE", "NONE", "2026-09-05"),
    ]


class TestPanelReusesTheAudit(unittest.TestCase):
    def test_the_panel_agrees_with_the_audit_row_for_row(self):
        trades = mixed()
        panel = divergence_panel(trades, CAP)
        summary = divergence_summary(trades)
        for key in ("system_expectancy", "discretionary_expectancy", "override_rate_pct",
                    "added_rate_pct", "trading_days", "counts", "reasons"):
            self.assertEqual(panel[key], summary[key], key)

    def test_the_panel_computes_no_expectancy_of_its_own(self):
        # A big discretionary winner must not move the system figure. The gates
        # make the same demand, and the page must not quietly break it.
        panel = divergence_panel(mixed(), CAP)
        self.assertAlmostEqual(panel["system_expectancy"], (400.0 - 200.0 + 300.0) / 3)
        self.assertAlmostEqual(panel["discretionary_expectancy"], 250.0)
        self.assertNotAlmostEqual(panel["system_expectancy"], panel["discretionary_expectancy"])


class TestAddedIsTheCountToWatch(unittest.TestCase):
    def test_added_is_counted_separately_from_other_overrides(self):
        panel = divergence_panel(mixed(), CAP)
        self.assertEqual(panel["added_count"], 2)
        self.assertEqual(panel["counts"]["skipped"], 1)
        self.assertEqual(panel["counts"]["different_contract"], 1)

    def test_breaching_the_cap_is_visible_on_the_panel(self):
        # 2 added across 3 trading days is 66.7% of days, over a 10% cap.
        panel = divergence_panel(mixed(), CAP)
        self.assertFalse(panel["discipline_ok"])
        self.assertIn("exceeds maximum", panel["discipline_reasons"][0])
        self.assertIn("Over cap", render_panel_html(panel))

    def test_staying_under_the_cap_reports_clean(self):
        trades = [row("system", "TAKE", "TAKE", f"2026-09-{d:02d}", pnl=100.0) for d in range(1, 11)]
        panel = divergence_panel(trades, CAP)
        self.assertTrue(panel["discipline_ok"])
        self.assertEqual(panel["discipline_reasons"], [])
        self.assertIn("Within cap", render_panel_html(panel))

    def test_the_override_rate_is_never_capped_even_when_additions_are(self):
        # One added trade alone. It breaches nothing, but the panel must still
        # report the override rate rather than suppressing it for being capped.
        trades = [row("discretionary", "NO_TRADE", "TAKE", "2026-09-01", reason="gut_call", pnl=100.0)]
        panel = divergence_panel(trades, 0.0)  # a cap of zero: the added trade breaches
        self.assertFalse(panel["discipline_ok"])
        self.assertAlmostEqual(panel["override_rate_pct"], 100.0)


class TestPanelHandlesNoData(unittest.TestCase):
    def test_an_empty_book_renders_without_claiming_zero(self):
        panel = divergence_panel([], CAP)
        self.assertIsNone(panel["system_expectancy"])
        self.assertIsNone(panel["discretionary_expectancy"])
        self.assertEqual(panel["added_count"], 0)
        self.assertTrue(panel["discipline_ok"])
        html = render_panel_html(panel)
        # An absent figure must not read as a rupee zero.
        self.assertIn("—", html)
        self.assertNotIn("₹0", html)

    def test_a_book_with_no_closed_trades_reports_a_dash_not_a_loss(self):
        panel = divergence_panel([row("system", "TAKE", "TAKE", "2026-09-01")], CAP)
        self.assertIsNone(panel["system_expectancy"])
        self.assertIn("—", render_panel_html(panel))

    def test_reasons_with_no_overrides_say_so(self):
        html = render_panel_html(divergence_panel(
            [row("system", "TAKE", "TAKE", "2026-09-01", pnl=100.0)], CAP))
        self.assertIn("No overrides recorded yet", html)


class TestRenderedPage(unittest.TestCase):
    def test_the_page_shows_both_expectancies_side_by_side(self):
        html = render_panel_html(divergence_panel(mixed(), CAP))
        self.assertIn("Expectancy &middot; system", html)
        self.assertIn("Expectancy &middot; discretionary", html)
        self.assertIn("+₹167", html)   # system
        self.assertIn("+₹250", html)   # discretionary

    def test_the_discretionary_number_is_labelled_report_only(self):
        # Two expectancies side by side is the moment the wrong one gets read as
        # an achievement, so the label is part of the feature.
        html = render_panel_html(divergence_panel(mixed(), CAP))
        self.assertIn("Report only. Never a validated result.", html)

    def test_the_page_carries_no_script(self):
        # It is rendered here, so a script would only be a way to reintroduce a
        # second, disagreeing computation of the same numbers.
        html = render_panel_html(divergence_panel(mixed(), CAP))
        self.assertNotIn("<script", html.lower())

    def test_a_meter_width_cannot_be_forced_out_of_range(self):
        # 2 added over 3 trading days is 4x the cap, so an unclamped bar would
        # spill out of the card.
        html = render_panel_html(divergence_panel(mixed(), CAP))
        widths = [float(value) for value, _ in _declared_widths(html)]
        self.assertTrue(widths)
        self.assertEqual(max(widths), 100.0)
        for width in widths:
            self.assertGreaterEqual(width, 0.0)
            self.assertLessEqual(width, 100.0)

    def test_a_meter_width_carries_its_unit(self):
        # A unitless non-zero width is invalid CSS and is dropped silently, so
        # the meter renders empty and reads as "no override" rather than a bug.
        html = render_panel_html(divergence_panel(mixed(), CAP))
        widths = _declared_widths(html)
        self.assertTrue(widths)
        for value, unit in widths:
            if float(value) != 0.0:
                self.assertEqual(unit, "%", f"width {value} is missing its unit")

    def test_codes_are_rendered_as_words_not_identifiers(self):
        # `different_contract` on a page reads as a typo rather than a category.
        html = render_panel_html(divergence_panel(mixed(), CAP))
        self.assertIn("gut call", html)
        self.assertIn("late entry", html)
        self.assertIn("better contract", html)
        self.assertIn("different contract", html)
        self.assertIn("aligned no trade", html)
        for code in ("gut_call", "different_contract", "aligned_no_trade"):
            self.assertNotIn(code, html)

    def test_write_panel_produces_one_self_contained_file(self):
        trades = mixed()
        with tempfile.TemporaryDirectory() as tmp:
            target = write_panel(trades, Path(tmp) / "nested" / "index.html", CAP)
            self.assertTrue(target.is_file())
            written = target.read_text(encoding="utf-8")
        self.assertEqual(written, render_panel_html(divergence_panel(trades, CAP)))
        self.assertIn("<!doctype html>", written)


class TestFailClosed(unittest.TestCase):
    def test_an_unexplained_override_reaches_the_page_as_an_error(self):
        # Fail closed, as everywhere else in this repo: the row that most needs
        # explaining must not be the one the page quietly omits.
        bad = [row("discretionary", "NO_TRADE", "TAKE", "2026-09-01", pnl=100.0)]
        with self.assertRaises(ValueError):
            divergence_panel(bad, CAP)

    def test_a_discrete_page_is_not_produced_from_a_bad_book(self):
        bad = [row("system", "TAKE", "SKIP", "2026-09-01")]  # skipped with no reason
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "index.html"
            with self.assertRaises(ValueError):
                write_panel(bad, target, CAP)
            self.assertFalse(target.exists())


class TestEscaping(unittest.TestCase):
    def test_dynamic_values_cannot_break_out_of_html_or_script(self):
        from fno.panel import contract_card, render_flux_page
        evil = "</script><script>alert(1)</script>"
        signals = {"days": [{"date": "2024-01-01", "updates": [{"label": evil}]}]}
        chosen = {
            "expiry": "2024-07-11", "strike": evil, "right": "CE",
            "entry_fill": 31.5, "stop_premium": 28.3, "target_premium": 39.5,
            "lot": 25, "stop_loss_inr": 56.17, "required_move_pct": 30.19,
            "net_target_inr": 175.0, "cost_inr": 49.0, "max_loss_inr": 836.58,
        }
        card = contract_card(chosen)["selection"]
        html_out = render_flux_page(
            {"panel": divergence_panel([], max_added_rate_pct=5.0),
             "contract": card, "ledger": ledger_card([]), "model": model_comparison(None)},
            signals, {"capital": {"paper_capital_inr": 100000}, "live": {}},
        )
        self.assertNotIn("</script><script>alert(1)</script>", html_out)
        self.assertIn("\\u003c/script\\u003e", html_out)


class TestFluxAnimation(unittest.TestCase):
    def test_update_receives_now_from_animate(self):
        from fno.panel import ledger_card, model_comparison, render_flux_page
        html = render_flux_page(
            {"panel": divergence_panel([], max_added_rate_pct=5.0),
             "contract": {}, "ledger": ledger_card([]), "model": model_comparison(None)},
            {"days": []},
            {"capital": {"paper_capital_inr": 100000}, "live": {}},
        )
        self.assertIn("update(dt, now)", html)
        self.assertIn("this.update(dt, now)", html)


class TestContractCardFigures(unittest.TestCase):
    def test_engine_values_are_displayed_not_recomputed(self):
        chosen = {
            "expiry": "2024-07-11", "strike": 15000.0, "right": "CE",
            "entry_fill": 31.5, "stop_premium": 28.3, "target_premium": 39.5,
            "lot": 25, "stop_loss_inr": 56.17, "required_move_pct": 30.19,
            "net_target_inr": 175.0, "cost_inr": 49.0, "max_loss_inr": 836.58,
        }
        selection = contract_card(chosen)["selection"]
        self.assertEqual(selection["stop_loss_inr"], 56.17)
        self.assertEqual(selection["required_move_pct"], 30.19)
        self.assertEqual(selection["net_target_inr"], 175.0)
        self.assertEqual(selection["charges"]["total"], 49.0)


if __name__ == "__main__":
    unittest.main()
