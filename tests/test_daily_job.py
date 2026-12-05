"""Checks for the daily job's honesty, which is the property worth pinning.

The job's failure mode is not crashing. It is publishing a number that looks
measured but is not: a rejection count for candidates that never existed, an
expectancy for a book with nothing closed, or a trade built from a feed that
stopped publishing three years ago. Each renders a confident page and would
survive a smoke test, so each gets an assertion here.
"""

import json
import pathlib
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import daily_job
from daily_job import UNDECIDED, no_trade_card, row_verdict
from fno import panel
from fno.panel import divergence_panel, ledger_card, model_comparison
from fno.books import validate_book
from fno import contract


class UndecidedIsNotANoTrade(unittest.TestCase):
    """A day with no chain must not read as a day the system declined."""

    def test_missing_feed_renders_undecided(self):
        """Undecided state should not render as 'No trade'."""
        card = no_trade_card("option_chain_unavailable")
        self.assertEqual(card["state"], "undecided")
        self.assertIn("NSE discontinued the F&O bhavcopy", card["refusal"])

    def test_undecided_states_no_rejection_count(self):
        """Undecided means no candidates were examined."""
        card = no_trade_card("option_chain_unavailable")
        self.assertNotIn("rejected_total", card)

    def test_undecided_explains_itself_in_words(self):
        """Undecided card should explain why."""
        card = no_trade_card("option_chain_unavailable")
        self.assertIn("05-Jul-2024", card["refusal"])

    def test_every_feed_refusal_is_undecided(self):
        """All UNDECIDED codes should produce undecided state."""
        for code in UNDECIDED:
            with self.subTest(code=code):
                card = no_trade_card(code)
                self.assertEqual(card["state"], "undecided")

    def test_a_gate_refusal_is_still_a_no_trade(self):
        """A filter that saw candidates and said no IS a result."""
        card = no_trade_card("rsi_max")
        self.assertEqual(card["state"], "no_trade")

    def test_an_empty_book_has_no_expectancy(self):
        """The ledger gate must not invent an expectancy for zero closed trades."""
        from fno.books import system_metrics
        metrics = system_metrics([])
        self.assertIsNone(metrics["net_expectancy"])
        self.assertEqual(metrics["closed_trades"], 0)
        # A page built from an empty book must render a dash, not a number.
        page = {
            "panel": divergence_panel([], max_added_rate_pct=5.0),
            "contract": {"state": "no_trade", "reason": "rsi_max"},
            "ledger": ledger_card([]),
            "model": model_comparison(None),
        }
        with tempfile.TemporaryDirectory() as d:
            target = pathlib.Path(d) / "index.html"
            panel.write_page(page, target)
            self.assertNotIn("INR nan", target.read_text())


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


class ShippedPathActuallyRuns(unittest.TestCase):
    def test_write_page_accepts_both_call_shapes(self):
        with tempfile.TemporaryDirectory() as d:
            target = pathlib.Path(d) / "index.html"
            page = {
                "panel": panel.divergence_panel([], max_added_rate_pct=5.0),
                "contract": {"state": "no_trade", "reason": "rsi_max"},
                "ledger": panel.ledger_card([]),
                "model": panel.model_comparison(None),
            }
            self.assertTrue(panel.write_page(page, target).exists())
            self.assertTrue(panel.write_page(
                page, target, {"days": []}, {"capital": {"paper_capital_inr": 100000}}
            ).exists())

    def test_missing_lot_timeline_is_derived_once_then_reused(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            lots = root / "derived" / "lot_timeline.json"
            fo = root / "fo"
            fo.mkdir()
            derived = [{"symbol": "NIFTY", "from": "2020-01-01", "lot": 25}]
            with patch.object(daily_job, "LOTS_PATH", lots), \
                 patch.object(daily_job, "FO_DEST", fo), \
                 patch.object(daily_job.nse, "lot_size_timeline", return_value=derived) as call:
                self.assertEqual(daily_job.lot_size("NIFTY", date(2024, 1, 1)), 25)
                self.assertEqual(daily_job.lot_size("NIFTY", date(2024, 1, 2)), 25)
            self.assertEqual(call.call_count, 1)
            self.assertTrue(lots.exists())

    def test_empty_archive_uses_configured_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            with patch.object(daily_job, "LOTS_PATH", root / "missing.json"), \
                 patch.object(daily_job, "FO_DEST", root), \
                 patch.object(daily_job.nse, "lot_size_timeline", return_value=[]):
                self.assertEqual(daily_job.lot_size("NIFTY", date(2024, 1, 1)), 25)

    def test_dte_bounds_come_from_trading_config_not_the_conditions_dict(self):
        bars = [{"date": (date(2024, 1, 1) - timedelta(days=60 - i)).isoformat(),
                 "close": 15000.0 + i, "high": 15010.0, "low": 14990.0,
                 "volume": 1000.0} for i in range(60)]
        chain = [{"expiry": "2024-01-08", "dte": 7, "strike": 15000.0,
                  "bid": 100.0, "ask": 100.0, "volume": 1000}]
        rows = [{"SYMBOL": "NIFTY", "OPTION_TYP": "CE", "EXPIRY_DT": "08-Jan-2024",
                 "STRIKE_PR": "15000", "CLOSE": "100", "CONTRACTS": "1000"}]
        with patch.object(daily_job.nse, "read_index_bars", return_value=bars), \
             patch.object(daily_job, "fo_rows", return_value=rows), \
             patch.object(daily_job, "lot_size", return_value=25):
            policy = {"capital": {"paper_capital_inr": 100000.0},
                      "risk": {"max_risk_per_trade_pct": 0.85}}
            outcome = daily_job.decide(date(2024, 1, 1), {"config_version": "x"}, policy)
        # No dte keys in conditions: the job reads them from trading config and
        # reaches the selector instead of raising KeyError.
        self.assertIn(outcome["refused"], ("no_viable_contract", None))
        self.assertNotEqual(outcome["refused"], "unconfigured:dte")

    def test_decide_uses_the_shared_session_builder(self):
        bars = [{"date": (date(2024, 1, 1) - timedelta(days=60 - i)).isoformat(),
                 "close": 15000.0 + i, "high": 15010.0, "low": 14990.0,
                 "volume": 1000.0} for i in range(60)]
        rows = [{"SYMBOL": "NIFTY", "OPTION_TYP": "CE", "EXPIRY_DT": "08-Jan-2024",
                 "STRIKE_PR": "15000", "CLOSE": "100", "CONTRACTS": "1000"}]
        policy = {"capital": {"paper_capital_inr": 100000.0},
                  "risk": {"max_risk_per_trade_pct": 0.85}}
        with patch.object(daily_job.nse, "read_index_bars", return_value=bars), \
             patch.object(daily_job, "fo_rows", return_value=rows), \
             patch.object(daily_job, "lot_size", return_value=25), \
             patch.object(daily_job, "build_session", wraps=daily_job.build_session) as call:
            daily_job.decide(date(2024, 1, 1),
                             {"config_version": "x", "dte_min": 3, "dte_max": 21}, policy)
        self.assertTrue(call.called)

    def test_build_signals_never_invents_model_confidence(self):
        signals = daily_job.build_signals(date(2024, 1, 1), {
            "refused": "rsi_max", "book": [{}], "features": {"trend": "up"},
        })
        update = signals["days"][0]["updates"][0]
        self.assertEqual(update["decision"], "no_trade")
        self.assertIsNone(update["contract"])
        self.assertEqual(update["no_trade_reason"], "rsi_max")
        self.assertTrue(all(v is None for v in update["model_confidence"].values()))

    def test_run_writes_signals_json_alongside_the_page(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            with patch.object(daily_job, "decide", return_value={
                    "refused": "rsi_max", "book": [{
                        "date": "2024-01-02", "provenance": "system",
                        "suggestion": "NO_TRADE", "action": "NONE", "net_pnl_inr": None,
                    }], "card": {"state": "no_trade"}}):
                self.assertEqual(daily_job.run(date(2024, 1, 2), root), 0)
            signals = json.loads((root / "signals.json").read_text())
            self.assertEqual(signals["instrument"], "NIFTY")
            self.assertEqual(signals["days"][0]["date"], "2024-01-02")
            self.assertTrue((root / "index.html").exists())

    def test_empty_nse_archive_falls_back_to_yahoo(self):
        bars = [{"date": (date(2024, 1, 1) - timedelta(days=i)).isoformat(),
                 "close": 15000.0 + i, "high": 15010.0, "low": 14990.0,
                 "volume": 1000.0} for i in range(60)]
        with tempfile.TemporaryDirectory() as d:
            rows = [{"SYMBOL": "NIFTY", "OPTION_TYP": "CE", "EXPIRY_DT": "08-Jan-2024",
                     "STRIKE_PR": "15000", "CLOSE": "100", "CONTRACTS": "1000"}]
            with patch.object(daily_job.nse, "read_index_bars", return_value=[]), \
                 patch.object(daily_job, "yahoo_index_bars", return_value=bars) as yahoo, \
                 patch.object(daily_job, "build_session") as built, \
                 patch.object(daily_job, "lot_size", return_value=25), \
                 patch.object(daily_job, "fo_rows", return_value=rows):
                daily_job.run(date(2024, 1, 2), pathlib.Path(d))
            yahoo.assert_called_once()
            self.assertTrue(built.called)

    def test_oracle_mode_reads_and_writes_state_only_through_oracle(self):
        import json
        bars = [{"date": (date(2024, 1, 1) - timedelta(days=60 - i)).isoformat(),
                 "close": 15000.0 + i, "high": 15010.0, "low": 14990.0,
                 "volume": 1000.0} for i in range(60)]
        out_row = {"date": "2024-01-02", "provenance": "system", "suggestion": "NO_TRADE",
                   "action": "NONE", "net_pnl_inr": None}
        conn = object()
        with tempfile.TemporaryDirectory() as d:
            with patch.object(daily_job.oracle, "load_index_cache", return_value=bars), \
                 patch.object(daily_job.oracle, "load_book", return_value=[]), \
                 patch.object(daily_job.oracle, "append_book_row") as append, \
                 patch.object(daily_job, "decide", return_value={
                     "refused": "rsi_max", "book": [out_row], "card": {"state": "no_trade"}}):
                self.assertEqual(daily_job.run(date(2024, 1, 2), pathlib.Path(d), conn=conn), 0)
            append.assert_called_once_with(conn, out_row)
            self.assertTrue((pathlib.Path(d) / "signals.json").exists())

    def test_oracle_mode_fails_closed_without_an_index_cache(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(daily_job.oracle, "load_index_cache", return_value=None):
                self.assertEqual(daily_job.run(date(2024, 1, 2), pathlib.Path(d), conn=object()), 2)
            self.assertFalse((pathlib.Path(d) / "index.html").exists())

    def test_the_job_appends_to_the_book_instead_of_rewriting_it(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            book = root / "book.jsonl"
            old = {"date": "2024-01-01", "provenance": "system", "suggestion": "NO_TRADE",
                   "action": "NONE", "net_pnl_inr": None}
            book.write_text(json.dumps(old, sort_keys=True) + "\n")
            new = {**old, "date": "2024-01-02"}
            with patch.object(daily_job, "BOOK_PATH", book), \
                 patch.object(daily_job, "decide", return_value={
                     "refused": "rsi_max", "book": [new], "card": {"state": "no_trade"}}):
                self.assertEqual(daily_job.run(date(2024, 1, 2), root), 0)
            rows = [json.loads(x) for x in book.read_text().splitlines()]
            self.assertEqual(rows, [old, new])


if __name__ == "__main__":
    unittest.main()