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
        self.assertIn("no genuine daily NIFTY chain persisted", card["refusal"])

    def test_undecided_states_no_rejection_count(self):
        """Undecided means no candidates were examined."""
        card = no_trade_card("option_chain_unavailable")
        self.assertNotIn("rejected_total", card)

    def test_undecided_explains_itself_in_words(self):
        """Undecided card should explain why."""
        card = no_trade_card("option_chain_unavailable")
        self.assertIn("public F&O archive", card["refusal"])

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


class EvidenceIsPublished(unittest.TestCase):
    """The static page has no Oracle driver; signals.json must carry the evidence."""

    def test_empty_book_has_no_expectancy_in_the_published_block(self):
        page = {
            "panel": divergence_panel([], max_added_rate_pct=5.0),
            "ledger": ledger_card([]),
            "model": model_comparison(None),
        }
        evidence = daily_job.build_evidence(page, [])
        self.assertEqual(evidence["closed_trades"], 0)
        self.assertIsNone(evidence["net_expectancy"])
        self.assertEqual(evidence["ledger"]["trade_count"], 0)
        self.assertEqual(evidence["model"]["state"], "pending")
        self.assertIsNone(evidence["go_no_go"])

    def test_closed_trade_expectancy_is_published(self):
        row = {
            "date": "2024-01-02", "provenance": "system", "suggestion": "TAKE",
            "action": "TAKE", "net_pnl_inr": 10.0,
        }
        page = {
            "panel": divergence_panel([row], max_added_rate_pct=5.0),
            "ledger": ledger_card([]),
            "model": model_comparison(None),
        }
        evidence = daily_job.build_evidence(page, [row])
        self.assertEqual(evidence["trading_days"], 1)
        self.assertEqual(evidence["closed_trades"], 1)
        self.assertEqual(evidence["net_expectancy"], 10.0)

    def test_go_no_go_result_is_passed_through(self):
        page = {
            "panel": divergence_panel([], max_added_rate_pct=5.0),
            "ledger": ledger_card([]),
            "model": model_comparison(None),
        }
        verdict = {"verdict": "no_go", "config_version": "gonogo-research-v1"}
        evidence = daily_job.build_evidence(page, [], verdict)
        self.assertEqual(evidence["go_no_go"], verdict)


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


class DailyFetchCache(unittest.TestCase):
    """A missing session file must never erase the Oracle index cache."""

    def test_main_does_not_overwrite_index_cache_with_empty_bars(self):
        conn = object()

        def missing_fo(day, dest):
            return {"date": "2026-12-16", "status": "missing"}

        def missing_index(day, dest):
            return {"date": "2026-12-16", "status": "missing"}

        with patch.object(daily_job.oracle, "connect", return_value=conn), \
             patch.object(daily_job.oracle, "load_index_cache", return_value=[{"close": 1.0}]), \
             patch.object(daily_job.oracle, "upsert_manifest"), \
             patch.object(daily_job.oracle, "put_index_cache") as put, \
             patch.object(daily_job.nse, "fetch_fo_day", missing_fo), \
             patch.object(daily_job.nse, "fetch_index_day", missing_index), \
             patch.object(daily_job.nse, "read_index_bars", return_value=[]), \
             patch.object(daily_job, "run", return_value=0), \
             patch.object(sys, "argv", ["daily_job.py", "--fetch", "--day", "2026-12-16"]):
            self.assertEqual(daily_job.main(), 0)
        put.assert_not_called()

    def test_main_writes_when_the_fetch_has_bars(self):
        conn = object()

        def ok_fo(day, dest):
            return {"date": "2026-12-16", "status": "ok"}

        def ok_index(day, dest):
            return {"date": "2026-12-16", "status": "ok"}

        with patch.object(daily_job.oracle, "connect", return_value=conn), \
             patch.object(daily_job.oracle, "load_index_cache", return_value=[
                 {"date": "2026-12-15", "close": 1.0}
             ]), \
             patch.object(daily_job.oracle, "upsert_manifest"), \
             patch.object(daily_job.oracle, "put_index_cache") as put, \
             patch.object(daily_job.nse, "fetch_fo_day", ok_fo), \
             patch.object(daily_job.nse, "fetch_index_day", ok_index), \
             patch.object(daily_job.nse, "read_index_bars", return_value=[{"date": "2026-12-16", "close": 1.0}]), \
             patch.object(daily_job, "run", return_value=0), \
             patch.object(sys, "argv", ["daily_job.py", "--fetch", "--day", "2026-12-16"]):
            self.assertEqual(daily_job.main(), 0)
        # Should merge existing (2026-12-15) with fetched (2026-12-16)
        put.assert_called_once()
        args, _ = put.call_args
        self.assertEqual(args[0], conn)
        self.assertEqual(args[1], "archive")
        self.assertEqual(args[2], "NIFTY")
        merged = args[3]
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["date"], "2026-12-15")
        self.assertEqual(merged[1]["date"], "2026-12-16")


class VerdictWording(unittest.TestCase):
    """The console line and the page must not disagree about what happened."""

    def test_unexpected_error_is_not_a_policy_refusal(self):
        with patch.object(daily_job.oracle, "connect", return_value=object()), \
             patch.object(daily_job, "run", side_effect=RuntimeError("boom")), \
             patch.object(sys, "argv", ["daily_job.py", "--day", "2026-12-16"]):
            self.assertEqual(daily_job.main(), 3)

    def test_missing_feed_is_reported_as_undecided(self):
        verdict = row_verdict({"refused": "option_chain_unavailable", "book": []})
        self.assertTrue(verdict.startswith("UNDECIDED"), verdict)

    def test_gate_refusal_is_reported_as_no_trade(self):
        verdict = row_verdict({"refused": "rsi_max", "book": []})
        self.assertTrue(verdict.startswith("NO_TRADE"), verdict)


class StatelessOraclePath(unittest.TestCase):
    """The production path reads and writes state only in Oracle."""

    def setUp(self):
        self.bars = [{"date": (date(2024, 1, 1) - timedelta(days=60 - i)).isoformat(),
                      "close": 15000.0 + i, "high": 15010.0, "low": 14990.0,
                      "volume": 1000.0} for i in range(60)]
        self.row = {"date": "2024-01-02", "provenance": "system",
                    "suggestion": "NO_TRADE", "action": "NONE", "net_pnl_inr": None}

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

    def test_fo_rows_reads_the_persisted_chain_from_oracle(self):
        rows = [{"SYMBOL": "NIFTY", "OPTION_TYP": "CE", "EXPIRY_DT": "08-Jan-2024",
                 "STRIKE_PR": "15000", "CLOSE": "100", "CONTRACTS": "1000"}]
        conn = object()
        with patch.object(daily_job.oracle, "load_option_chain",
                          return_value={"rows": rows, "source": "nse_public_archive"}) as load:
            self.assertEqual(daily_job.fo_rows(date(2024, 1, 8), conn), rows)
            load.assert_called_once_with(conn, "2024-01-08", "NIFTY")
        with patch.object(daily_job.oracle, "load_option_chain", return_value=None):
            self.assertIsNone(daily_job.fo_rows(date(2024, 1, 8), object()))

    def test_decide_fails_closed_without_a_persisted_chain(self):
        policy = {"capital": {"paper_capital_inr": 100000.0},
                  "risk": {"max_risk_per_trade_pct": 0.85}}
        conn = object()
        with patch.object(daily_job, "fo_rows", return_value=None):
            outcome = daily_job.decide(date(2026, 12, 16), {"config_version": "x"},
                                       policy, conn, bars=self.bars)
        self.assertEqual(outcome["refused"], "option_chain_unavailable")

    def test_lot_size_comes_from_oracle_config_with_configured_fallback(self):
        with patch.object(daily_job.oracle, "load_config",
                          return_value=[{"symbol": "NIFTY", "from": "2020-01-01", "lot": 25}]) as load:
            self.assertEqual(daily_job.lot_size("NIFTY", date(2024, 1, 1), object()), 25)
            self.assertTrue(load.called)
        with patch.object(daily_job.oracle, "load_config", return_value=None):
            # Config fallback for a date before the 2025 cutover is 25.
            self.assertEqual(daily_job.lot_size("NIFTY", date(2024, 1, 1), object()), 25)

    def test_dte_bounds_come_from_trading_config(self):
        rows = [{"SYMBOL": "NIFTY", "OPTION_TYP": "CE", "EXPIRY_DT": "08-Jan-2024",
                 "STRIKE_PR": "15000", "CLOSE": "100", "CONTRACTS": "1000"}]
        policy = {"capital": {"paper_capital_inr": 100000.0},
                  "risk": {"max_risk_per_trade_pct": 0.85}}
        with patch.object(daily_job, "fo_rows", return_value=rows), \
             patch.object(daily_job, "lot_size", return_value=25):
            outcome = daily_job.decide(date(2024, 1, 1), {"config_version": "x", "flux": {"macd_weight": 0.2, "rsi_weight": 0.2,
                                              "breadth_weight": 0.2, "volume_weight": 0.3},
                 "bias_thresholds": {"strong_bullish_momentum": 0.7,
                                     "bullish_momentum": 0.3,
                                     "bearish_momentum": -0.3,
                                     "strong_bearish_momentum": -0.7}},
                                       policy, object(), bars=self.bars)
        self.assertIn(outcome["refused"], ("no_viable_contract", None))
        self.assertNotEqual(outcome["refused"], "unconfigured:dte")

    def test_decide_uses_the_shared_session_builder(self):
        rows = [{"SYMBOL": "NIFTY", "OPTION_TYP": "CE", "EXPIRY_DT": "08-Jan-2024",
                 "STRIKE_PR": "15000", "CLOSE": "100", "CONTRACTS": "1000"}]
        policy = {"capital": {"paper_capital_inr": 100000.0},
                  "risk": {"max_risk_per_trade_pct": 0.85}}
        with patch.object(daily_job, "fo_rows", return_value=rows), \
             patch.object(daily_job, "lot_size", return_value=25), \
             patch.object(daily_job, "build_session", wraps=daily_job.build_session) as call:
            daily_job.decide(date(2024, 1, 1), {"config_version": "x", "flux": {"macd_weight": 0.2, "rsi_weight": 0.2,
                                              "breadth_weight": 0.2, "volume_weight": 0.3},
                 "bias_thresholds": {"strong_bullish_momentum": 0.7,
                                     "bullish_momentum": 0.3,
                                     "bearish_momentum": -0.3,
                                     "strong_bearish_momentum": -0.7}},
                             policy, object(), bars=self.bars)
        self.assertTrue(call.called)

    def test_build_signals_never_invents_model_confidence(self):
        signals = daily_job.build_signals(date(2024, 1, 1), {
            "refused": "rsi_max", "book": [{}], "features": {"trend": "up"},
        })
        update = next(u for u in signals["days"][0]["updates"] if u.get("published"))
        self.assertEqual(update["decision"], "no_trade")
        self.assertIsNone(update["contract"])
        self.assertEqual(update["no_trade_reason"], "rsi_max")
        self.assertTrue(all(v is None for v in update["model_confidence"].values()))

    def test_shadow_advisory_is_recorded_but_never_decides(self):
        opinion = {"state": "advisory", "decision": "TAKE", "confidence": 0.99,
                   "model": "tev1", "note": "Advisory only", "reason": None}
        with patch.object(daily_job.models, "shadow_advisory", return_value=opinion):
            signals = daily_job.build_signals(date(2024, 1, 1), {
                "refused": "rsi_max", "book": [{}], "features": {"trend": "up"},
            })
        self.assertEqual(signals["shadow_advisory"], opinion)
        update = next(u for u in signals["days"][0]["updates"] if u.get("published"))
        self.assertEqual(update["decision"], "no_trade")
        self.assertIsNone(update["contract"])
        self.assertTrue(all(v is None for v in update["model_confidence"].values()))

    def test_signals_carry_live_snapshot(self):
        signals = daily_job.build_signals(date(2024, 1, 20), {
            "refused": "rsi_max", "book": [self.row],
        }, live={"state": "ok", "nifty": {"last": 1.0}})
        self.assertEqual(signals["live"]["nifty"]["last"], 1.0)

    def test_signals_carry_daily_structure(self):
        bars = [{"date": f"2024-01-{i + 1:02d}", "open": 100.0 + i,
                 "high": 102.0 + i, "low": 99.0 + i, "close": 101.0 + i}
                for i in range(20)]
        signals = daily_job.build_signals(date(2024, 1, 20), {
            "refused": "rsi_max", "book": [self.row],
        }, bars=bars)
        self.assertEqual(signals["structure"]["state"], "ok")
        self.assertEqual(len(signals["structure"]["candles"]), 20)

    def test_signals_emit_two_slots_and_sparkline(self):
        signals = daily_job.build_signals(date(2024, 1, 1), {
            "refused": "rsi_max", "book": [self.row],
        }, bars=[{"date": "2024-01-01", "close": 24000.0},
                 {"date": "2024-01-02", "close": 24100.0}])
        updates = signals["days"][0]["updates"]
        self.assertEqual([u["slot"] for u in updates], ["09:00", "12:00"])
        self.assertFalse(updates[0]["published"])
        self.assertTrue(updates[1]["published"])
        self.assertEqual(len(signals["sparkline"]), 2)

    def test_signals_carry_the_sector_map(self):
        signals = daily_job.build_signals(date(2024, 1, 1), {
            "refused": "rsi_max", "book": [self.row],
        }, sector_map={"state": "ok", "benchmark": "NIFTY 50"})
        self.assertEqual(signals["sector"]["state"], "ok")

    def test_signals_carry_the_visual_flux_readout(self):
        conditions = {"flux": {"macd_weight": 0.2, "rsi_weight": 0.2,
                               "breadth_weight": 0.2, "volume_weight": 0.3},
                      "bias_thresholds": {"strong_bullish_momentum": 0.7,
                                          "bullish_momentum": 0.3,
                                          "bearish_momentum": -0.3,
                                          "strong_bearish_momentum": -0.7}}
        signals = daily_job.build_signals(date(2024, 1, 1), {
            "refused": "rsi_max", "book": [self.row],
            "features": {"trend": "up", "rsi": 70.0, "breadth": 0.8},
        }, conditions)
        flux = next(u for u in signals["days"][0]["updates"] if u.get("published"))["flux"]
        self.assertEqual(flux["trend"], "up")
        self.assertIn(flux["direction"], ("bullish", "strong_bullish"))

    def test_run_writes_signals_and_appends_to_oracle(self):
        conn = object()
        with tempfile.TemporaryDirectory() as d:
            with patch.object(daily_job.oracle, "connect", return_value=conn) as connect, \
                 patch.object(daily_job.oracle, "load_index_cache", return_value=self.bars), \
                 patch.object(daily_job.oracle, "load_book", return_value=[]), \
                 patch.object(daily_job.oracle, "load_config", return_value=None), \
                 patch.object(daily_job.oracle, "load_json", return_value=[]), \
                 patch.object(daily_job.oracle, "append_book_row") as append, \
                 patch.object(daily_job.oracle, "append_json") as append_json, \
                 patch.object(daily_job, "decide", return_value={
                     "refused": "rsi_max", "book": [self.row], "card": {"state": "no_trade"}}):
                self.assertEqual(
                    daily_job.run(
                        date(2024, 1, 2),
                        pathlib.Path(d) / "public",  # fresh checkouts have no out dir
                        conn=conn,
                        live_snapshot={"state": "unavailable", "reason": "fixture"},
                        equity_snapshot={
                            "state": "unavailable",
                            "reason": ["fixture feed unavailable"],
                            "missing_fields": ["five_minute_stock_candles"],
                            "signals": [],
                            "metrics": {"closed_trades": 0, "net_pnl_inr": 0.0, "net_expectancy": None},
                        },
                    ),
                    0,
                )
            connect.assert_not_called()
            append.assert_called_once_with(conn, self.row)
            equity_calls = [
                call for call in append_json.call_args_list
                if call.kwargs.get("state") == "equity_intraday"
            ]
            self.assertEqual(len(equity_calls), 1)
            equity_payload = equity_calls[0].kwargs["payload"]
            self.assertEqual(equity_payload["state"], "unavailable")
            self.assertEqual(equity_payload["signals"], [])
            self.assertFalse(equity_payload["live_generation_enabled"])
            self.assertTrue(any(
                call.kwargs.get("state") != "equity_intraday"
                for call in append_json.call_args_list
            ))
            signals = json.loads((pathlib.Path(d) / "public" / "signals.json").read_text())
            self.assertEqual(signals["days"][0]["date"], "2024-01-02")
            self.assertIn("evidence", signals)
            self.assertIsNone(signals["evidence"]["net_expectancy"])
            self.assertEqual(signals["equity_intraday"]["state"], "unavailable")
            self.assertFalse(signals["evidence"]["equity_intraday"]["live_trading_enabled"])
            self.assertTrue((pathlib.Path(d) / "public" / "index.html").exists())
            headers = (pathlib.Path(d) / "public" / "_headers").read_text()
            self.assertIn("X-Frame-Options: DENY", headers)
            self.assertIn("frame-ancestors 'none'", headers)

    def test_run_fails_closed_without_an_oracle_index_cache(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(daily_job.oracle, "connect", return_value=object()), \
                 patch.object(daily_job.oracle, "load_index_cache", return_value=None):
                self.assertEqual(daily_job.run(date(2024, 1, 2), pathlib.Path(d)), 2)
            self.assertFalse((pathlib.Path(d) / "index.html").exists())

    def test_no_local_state_paths_remain_in_the_job(self):
        source = (pathlib.Path(daily_job.__file__)).read_text()
        for forbidden in ("BOOK_PATH", "MANIFEST", "LOTS_PATH", "read_book()", "--oracle"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()