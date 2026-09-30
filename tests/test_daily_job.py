"""Checks for the daily job's honesty, which is the property worth pinning.

The job's failure mode is not crashing. It is publishing a number that looks
measured but is not: a rejection count for candidates that never existed, an
expectancy for a book with nothing closed, or a trade built from a feed that
stopped publishing three years ago. Each renders a confident page and would
survive a smoke test, so each gets an assertion here.
"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

from daily_job import UNDECIDED, no_trade_card, row_verdict
from fno.books import validate_book
from fno.panel import (
    divergence_panel,
    ledger_card,
    model_comparison,
    render_page_html,
)


def render(contract_card: dict) -> str:
    """A real page with real empty sections, so the assertions see real markup."""
    return render_page_html(
        {
            "panel": divergence_panel([], 10.0),
            "contract": contract_card,
            "ledger": ledger_card([]),
            "model": model_comparison(None),
        }
    )


class UndecidedIsNotANoTrade(unittest.TestCase):
    """A day with no chain must not read as a day the system declined."""

    def test_missing_feed_renders_undecided(self):
        html = render(no_trade_card("option_chain_unavailable"))
        self.assertIn("<h2>Undecided</h2>", html)
        # Scoped to the heading: "aligned no trade" is a legitimate phrase in the
        # divergence table and is not the contract card declining.
        self.assertNotIn("<h2>No trade</h2>", html)

    def test_undecided_states_no_rejection_count(self):
        # The count is the trap. Nothing was examined, so any number here would
        # be invented, and the no-trade renderer prints one unconditionally.
        html = render(no_trade_card("option_chain_unavailable"))
        self.assertNotIn("candidate(s) rejected", html)

    def test_undecided_explains_itself_in_words(self):
        html = render(no_trade_card("option_chain_unavailable"))
        self.assertIn("05-Jul-2024", html)
        self.assertIn("Fyers", html)

    def test_every_feed_refusal_is_undecided(self):
        for code in UNDECIDED:
            with self.subTest(code=code):
                self.assertIn("<h2>Undecided</h2>", render(no_trade_card(code)))

    def test_a_gate_refusal_is_still_a_no_trade(self):
        # The other direction: a filter that saw candidates and said no IS a
        # result, and must keep reading as one.
        html = render(no_trade_card("rsi_max"))
        self.assertIn("<h2>No trade</h2>", html)
        self.assertIn("candidate(s) rejected", html)

    def test_an_empty_book_has_no_expectancy(self):
        # A book with nothing closed has no expectancy, so no comparison can be
        # rendered from it.
        html = render(no_trade_card("option_chain_unavailable"))
        self.assertIn("No trades recorded yet", html)
        self.assertNotIn("NaN", html)
        self.assertNotIn("Infinity", html)


class BookRowsStayValid(unittest.TestCase):
    """Rows must pass the validator that judges divergence.

    `books.reason` is a closed set answering "why did the owner differ from the
    system". A gate refusal is not an owner override, so a row carrying one in
    `reason` fails validation, and working around that failure would corrupt the
    override audit.
    """

    def test_an_aligned_no_trade_row_needs_no_reason(self):
        row = {
            "date": "2026-09-30",
            "provenance": "system",
            "suggestion": "NO_TRADE",
            "action": "NONE",
            "gate_code": "rsi_max",
            "net_pnl_inr": None,
        }
        ok, problems = validate_book([row])
        self.assertTrue(ok, problems)

    def test_a_taken_row_must_record_both_contracts(self):
        # Without `contract` the classifier reads the row as a contract mismatch
        # and demands a reason a paper run cannot honestly give.
        base = {
            "date": "2021-05-20",
            "provenance": "system",
            "suggestion": "TAKE",
            "action": "TAKE",
            "net_pnl_inr": None,
        }
        with_one = {**base, "system_contract": "2021-05-27 15250.0 CE"}
        ok, problems = validate_book([with_one])
        self.assertFalse(ok)
        self.assertTrue(any("reason code" in p for p in problems), problems)

        both = {
            **base,
            "system_contract": "2021-05-27 15250.0 CE",
            "contract": "2021-05-27 15250.0 CE",
        }
        ok, problems = validate_book([both])
        self.assertTrue(ok, problems)


class VerdictWording(unittest.TestCase):
    """The console line and the page must not disagree about what happened."""

    def test_missing_feed_is_reported_as_undecided(self):
        verdict = row_verdict({"refused": "option_chain_unavailable", "book": []})
        self.assertTrue(verdict.startswith("UNDECIDED"), verdict)

    def test_gate_refusal_is_reported_as_no_trade(self):
        verdict = row_verdict({"refused": "rsi_max", "book": []})
        self.assertTrue(verdict.startswith("NO_TRADE"), verdict)


if __name__ == "__main__":
    unittest.main()