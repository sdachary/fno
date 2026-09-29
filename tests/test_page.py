import tempfile
import unittest
from pathlib import Path

from fno.contract import NoViableContract, select_contract
from fno.ledger import settle
from fno.panel import (
    contract_card,
    divergence_panel,
    ledger_card,
    model_comparison,
    render_page_html,
    write_page,
)

CAP = 10.0
LOT = 25
RISK = 800.0
SLIPPAGE = 0.5


def cand(strike, ask, bid, volume=5000, dte=7, right="CE", expiry="2024-07-11"):
    """A candidate quote, matching the shape `select_contract` validates."""
    return {
        "strike": strike,
        "expiry": expiry,
        "dte": dte,
        "right": right,
        "ask": ask,
        "bid": bid,
        "volume": volume,
        "open_interest": 999999,
    }


def pick(candidates, **overrides):
    kwargs = dict(lot=LOT, risk_inr=RISK, slippage=SLIPPAGE, stop_pct=0.5, min_volume=100)
    kwargs.update(overrides)
    return select_contract(candidates, **kwargs)


def trade(provenance, suggestion, action, date, reason=None, pnl=None, **extra):
    return {
        "provenance": provenance,
        "suggestion": suggestion,
        "action": action,
        "date": date,
        "reason": reason,
        "net_pnl_inr": pnl,
        **extra,
    }


def book():
    """A short book, built by reading the validator rather than from memory."""
    return [
        trade("system", "TAKE", "TAKE", "2026-09-01", pnl=400.0),
        trade("system", "TAKE", "TAKE", "2026-09-02", pnl=-200.0),
        trade("system", "TAKE", "SKIP", "2026-09-03", reason="gut_call"),
        trade("discretionary", "NO_TRADE", "TAKE", "2026-09-03", reason="late_entry", pnl=900.0),
    ]


def fills():
    """Two real `settle` rows, so the ledger is built from priced trades."""
    return [
        settle(entry_ask=20.0, exit_bid=40.0, lot=LOT, slippage=SLIPPAGE,
               symbol="NIFTY 24000 CE", trade_date="2026-09-01"),
        settle(entry_ask=18.0, exit_bid=4.0, lot=LOT, slippage=SLIPPAGE,
               symbol="NIFTY 24000 CE", trade_date="2026-09-02"),
    ]


def _signed(value):
    """The page's own money format, so a test pins the rendered string."""
    return f"{'+' if value >= 0 else '−'}₹{abs(value):,.0f}"


def no_trade_card():
    """A card from a selection that nothing survived, built once and reused."""
    try:
        pick([cand(24000, 90.0, 88.0)])  # over the risk limit
    except NoViableContract as exc:
        return contract_card(exc)
    raise AssertionError("this candidate should not have been tradeable")


def page(contract=None, rows=None, models=None):
    """Assemble a page. `contract` is an already-built card, never a selection."""
    return {
        "panel": divergence_panel(book(), CAP),
        "contract": contract if contract is not None else contract_card(pick([cand(24000, 20.0, 18.0)])),
        "ledger": ledger_card(rows if rows is not None else fills()),
        "model": model_comparison(models),
    }


class TestContractCardReusesTheSelector(unittest.TestCase):
    def test_the_card_quotes_the_selector_and_adds_no_risk_figure_of_its_own(self):
        selection = pick([cand(24000, 20.0, 18.0)])
        card = contract_card(selection)
        # If the card recomputed anything, these could drift apart silently.
        for key in ("max_loss_inr", "stop_loss_inr", "net_target_inr", "entry_fill",
                    "stop_premium", "target_premium", "required_move_pct", "charges"):
            self.assertEqual(card["selection"][key], selection[key], key)

    def test_the_maximum_loss_shown_is_the_figure_the_limit_binds(self):
        card = contract_card(pick([cand(24000, 20.0, 18.0)]))
        self.assertLessEqual(card["selection"]["max_loss_inr"], RISK)

    def test_the_card_reports_what_the_filters_rejected(self):
        selection = pick([cand(24000, 20.0, 18.0), cand(24100, 90.0, 88.0)])
        card = contract_card(selection)
        self.assertEqual(card["state"], "trade")
        self.assertGreater(card["rejected_total"], 0)

    def test_the_target_quoted_is_net_of_charges_not_the_gross_one(self):
        # A target quoted gross would promise more than the trade can deliver.
        # The two differ by exactly the round trip, so this pins which is shown.
        selection = pick([cand(24000, 20.0, 18.0)])
        card = contract_card(selection)
        html = render_page_html(page(contract=card))
        self.assertIn(_signed(selection["net_target_inr"]), html)
        self.assertNotIn(_signed(selection["gross_target_inr"]), html)

    def test_the_loss_quoted_at_risk_is_the_stop_not_the_ticket(self):
        selection = pick([cand(24000, 20.0, 18.0)])
        card = contract_card(selection)
        html = render_page_html(page(contract=card))
        self.assertIn(_signed(-selection["stop_loss_inr"]), html)
        # The ticket cost is a different, larger number. Showing it here would
        # understate the risk by whatever the round trip costs.
        self.assertNotIn(_signed(-selection["cost_inr"]), html)

    def test_the_maximum_loss_on_the_page_is_the_figure_the_gate_checks(self):
        selection = pick([cand(24000, 20.0, 18.0)])
        card = contract_card(selection)
        html = render_page_html(page(contract=card))
        self.assertIn(f"Max loss ₹{selection['max_loss_inr']:,.2f}", html)

    def test_a_premium_keeps_its_decimals_because_affordability_turns_on_them(self):
        html = render_page_html(page())
        # Rounding to whole rupees would erase the difference between an
        # affordable premium and one the risk limit refuses.
        self.assertIn("₹20.50", html)


class TestNoTradeState(unittest.TestCase):
    def test_declining_to_trade_is_rendered_with_the_reason_it_declined(self):
        card = no_trade_card()
        self.assertEqual(card["state"], "no_trade")
        self.assertGreater(card["rejected_total"], 0)
        html = render_page_html(page(contract=card))
        # The reason is the whole content of a no-trade card. Without it,
        # "no trade" is indistinguishable from a broken pipeline.
        self.assertIn("max loss over limit", html)
        self.assertIn("rejected", html)

    def test_an_empty_card_is_a_result_not_a_failure(self):
        html = render_page_html(page(contract=no_trade_card()))
        self.assertIn("No trade", html)
        self.assertIn("max loss over limit", html)
        self.assertIn("result rather than a failure", html)


class TestLedger(unittest.TestCase):
    def test_the_footer_is_the_sum_of_the_rows_printed_above_it(self):
        rows = fills()
        card = ledger_card(rows)
        self.assertAlmostEqual(card["net_total"], sum(r["net_pnl_inr"] for r in rows))
        self.assertAlmostEqual(
            card["charges_total"], sum(r["charges"]["total"] for r in rows)
        )
        # gross is net plus the charges taken out of it, or the two columns
        # would not reconcile for a reader adding them up.
        self.assertAlmostEqual(card["gross_total"], card["net_total"] + card["charges_total"])

    def test_a_winner_and_a_loser_are_counted_separately(self):
        card = ledger_card(fills())
        self.assertEqual((card["wins"], card["losses"]), (1, 1))
        self.assertEqual(card["trade_count"], 2)

    def test_charges_are_shown_itemised_by_each_row_not_only_in_a_total(self):
        # An empty ledger has no rows to itemise, so this needs real fills.
        html = render_page_html(page(rows=fills()))
        self.assertIn("Charges", html)
        self.assertIn("Running", html)

    def test_an_empty_ledger_says_so_and_claims_no_zero(self):
        card = ledger_card([])
        self.assertEqual(card["trade_count"], 0)
        self.assertEqual(card["net_total"], 0.0)
        html = render_page_html(page(rows=[]))
        self.assertIn("No trades recorded yet", html)

    def test_a_row_missing_a_figure_is_refused_rather_than_rendered_blank(self):
        broken = [{"entry_fill": 20.0}]
        with self.assertRaises(ValueError) as caught:
            ledger_card(broken)
        self.assertIn("missing", str(caught.exception))


class TestModelComparison(unittest.TestCase):
    def test_nothing_evaluated_reads_as_pending_not_as_a_passed_gate(self):
        for entries in (None, []):
            comparison = model_comparison(entries)
            self.assertEqual(comparison["state"], "pending")
            self.assertIn("Not yet evaluated", comparison["verdict"])

    def test_a_model_that_beats_the_baseline_is_credited(self):
        comparison = model_comparison([
            {"name": "rules only", "role": "baseline", "trades": 40, "net_expectancy": 200.0},
            {"name": "Laya", "trades": 40, "net_expectancy": 260.0},
        ])
        self.assertEqual(comparison["state"], "edge")
        self.assertEqual(comparison["winners"], ["Laya"])

    def test_a_model_that_does_not_beat_the_baseline_says_so(self):
        comparison = model_comparison([
            {"name": "rules only", "role": "baseline", "trades": 40, "net_expectancy": 200.0},
            {"name": "Jev", "trades": 40, "net_expectancy": 150.0},
        ])
        self.assertEqual(comparison["state"], "no_edge")
        self.assertEqual(comparison["winners"], [])

    def test_a_model_with_no_trades_is_not_given_an_expectancy(self):
        # An expectancy over zero trades is an absent figure, not a small one.
        # Treating it as a score would reward a model for producing no evidence.
        comparison = model_comparison([
            {"name": "rules only", "role": "baseline", "trades": 40, "net_expectancy": 200.0},
            {"name": "unrun", "trades": 0, "net_expectancy": 999.0},
        ])
        self.assertEqual(comparison["state"], "pending")
        self.assertIn("Not yet evaluated", comparison["verdict"])

    def test_without_a_baseline_there_is_nothing_to_compare_against(self):
        comparison = model_comparison([{"name": "Laya", "trades": 40, "net_expectancy": 260.0}])
        self.assertEqual(comparison["state"], "no_baseline")

    def test_the_baseline_is_labelled_so_a_model_is_never_its_own_control(self):
        html = render_page_html(page(models=[
            {"name": "rules only", "role": "baseline", "trades": 40, "net_expectancy": 200.0},
            {"name": "Laya", "trades": 40, "net_expectancy": 260.0},
        ]))
        self.assertIn("baseline", html)
        self.assertIn("beats baseline", html)


class TestThePageItself(unittest.TestCase):
    def test_all_four_sections_are_present(self):
        html = render_page_html(page())
        for heading in ("Expectancy &middot; system", "Contract", "Ledger", "Model comparison"):
            self.assertIn(heading, html, heading)

    def test_the_page_carries_no_script(self):
        # A script would be a second, disagreeing implementation of the numbers.
        self.assertNotIn("<script", render_page_html(page()).lower())

    def test_the_page_shows_the_no_trade_state_instead_of_an_empty_contract_card(self):
        html = render_page_html(page(contract=no_trade_card()))
        self.assertIn("No trade", html)
        self.assertNotIn("Max loss", html)

    def test_write_page_produces_one_self_contained_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = write_page(page(), Path(tmp) / "nested" / "index.html")
            self.assertTrue(target.is_file())
            written = target.read_text(encoding="utf-8")
        self.assertEqual(written, render_page_html(page()))
        self.assertIn("<!doctype html>", written)

    def test_a_bad_book_is_refused_before_a_page_could_be_written(self):
        # A skipped system trade with no reason is invalid input. It must raise
        # rather than render a page that silently omits the reason.
        bad = [trade("system", "TAKE", "SKIP", "2026-09-01")]
        with self.assertRaises(ValueError):
            divergence_panel(bad, CAP)


if __name__ == "__main__":
    unittest.main()
