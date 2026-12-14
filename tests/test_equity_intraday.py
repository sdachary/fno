"""Offline checks for the non-options intraday equity paper engine."""

import copy
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fno import equity_intraday
from fno.datasources.base import Candle

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")
START = datetime(2026, 12, 10, 9, 15, tzinfo=IST)


def candles(closes, volumes=None, lows=None, highs=None):
    volumes = volumes or [1000.0] * len(closes)
    lows = lows or [close - 0.14 for close in closes]
    highs = highs or [close + 0.35 for close in closes]
    result = []
    for index, close in enumerate(closes):
        result.append(Candle(
            timestamp=START.replace(hour=9, minute=15) + timedelta(minutes=5 * index),
            open=close - 0.03,
            high=highs[index],
            low=lows[index],
            close=close,
            volume=volumes[index],
        ))
    return tuple(result)


def setup_a_candles():
    closes = [100.0] * 20 + [101.2]
    volumes = [1000.0] * 20 + [6000.0]
    lows = [99.85] * 20 + [100.95]
    highs = [100.35] * 20 + [101.4]
    return candles(closes, volumes, lows, highs)


def setup_b_candles():
    closes = [100.24] * 21 + [100.30]
    lows = [close - 0.30 for close in closes]
    highs = [close + 0.19 for close in closes]
    lows[-1] = 100.00
    highs[-1] = 100.49
    return candles(closes, lows=lows, highs=highs)


def nifty_candles(count=21):
    closes = [99.0 + 0.04 * index for index in range(count)]
    return candles(closes, lows=[close - 0.4 for close in closes])


def setup_b_candles_until(close_hour, close_minute):
    close_minutes = close_hour * 60 + close_minute
    count = (close_minutes - (9 * 60 + 15)) // 5
    closes = [100.24] * count
    lows = [close - 0.30 for close in closes]
    highs = [close + 0.19 for close in closes]
    closes[-1] = 100.30
    lows[-1] = 100.00
    highs[-1] = 100.49
    return candles(closes, lows=lows, highs=highs)


def late_nifty_candles():
    closes = [99.0 + 0.01 * index for index in range(68)]
    return candles(closes, lows=[close - 0.4 for close in closes])


def late_setup_a_candles():
    closes = [99.20 + 0.005 * index for index in range(67)] + [100.0]
    volumes = [1000.0] * 67 + [2500.0]
    return candles(closes, volumes)


def late_setup_b_candles():
    closes = [100.24] * 67 + [100.30]
    lows = [close - 0.30 for close in closes]
    highs = [close + 0.19 for close in closes]
    lows[-1] = 100.00
    highs[-1] = 100.49
    return candles(closes, lows=lows, highs=highs)


def continuation_candles(specs, start_hour=11, start_minute=0):
    timestamp = START.replace(hour=start_hour, minute=start_minute)
    result = []
    for open_price, high, low, close in specs:
        result.append(Candle(
            timestamp=timestamp,
            open=open_price,
            high=high,
            low=low,
            close=close,
            volume=1000.0,
        ))
        timestamp += timedelta(minutes=5)
    return tuple(result)


def candidate(
    symbol="ABC",
    setup="A",
    gap=1.0,
    series=None,
    quote_at=None,
    index="NIFTY 50",
):
    series = series or (setup_a_candles() if setup == "A" else setup_b_candles())
    quote_at = quote_at or START.replace(hour=11, minute=5)
    return equity_intraday.EquityCandidate(
        symbol=symbol,
        index=index,
        average_turnover_inr=3_000_000_000.0,
        average_turnover_sessions=20,
        bid=101.19 if setup == "A" else 100.29,
        ask=101.21 if setup == "A" else 100.31,
        gap_pct=gap,
        catalyst="approved corporate update",
        catalyst_known=True,
        fo_banned=False,
        near_circuit=False,
        results_today=False,
        result_is_catalyst=False,
        pre_open_volume=2_000_000.0,
        relative_volume=2.5,
        quote_at=quote_at,
        candles=series,
    )


def universe_members():
    nifty = (
        "ABC", "ONE", "TWO", "THREE", "LOW", "HIGH", "MID", "GHI", "DEF"
    )
    members = [("NIFTY 50", symbol) for symbol in nifty]
    members.extend(("NIFTY 50", f"NIFTY{i:02d}") for i in range(50 - len(nifty)))
    members.extend(("NIFTY NEXT 50", f"NEXT{i:02d}") for i in range(50))
    return tuple(members)


def market(at_hour=11, at_minute=5):
    return equity_intraday.MarketContext(
        at=START.replace(hour=at_hour, minute=at_minute),
        nifty_previous_close=98.50,
        nifty_candles=nifty_candles(),
        vix=14.0,
        previous_vix=14.5,
        macro_event=False,
        monthly_expiry=False,
        universe_complete=True,
        universe_date=START.date(),
        universe_members=universe_members(),
    )


def evaluate(candidates, context, config, state=None):
    state = state or equity_intraday.RiskState.for_session(
        context.at.astimezone(IST).date()
    )
    return equity_intraday.evaluate_lab(candidates, context, config, state)


class ConfigFailsClosed(unittest.TestCase):
    def test_shipped_config_is_paper_only(self):
        config = equity_intraday.load_config(ROOT / "config/equity_intraday.toml")
        self.assertEqual(config["mode"]["status"], "paper")
        self.assertFalse(config["mode"]["live_generation_enabled"])
        self.assertEqual(config["mode"]["allowed_sides"], ["long"])

    def test_missing_threshold_is_unconfigured(self):
        source = (ROOT / "config/equity_intraday.toml").read_text()
        source = source.replace("daily_loss_stop_inr = 500.0\n", "")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "equity.toml"
            path.write_text(source)
            with self.assertRaisesRegex(ValueError, "unconfigured: risk.daily_loss_stop_inr"):
                equity_intraday.load_config(path)

    def test_invalid_numeric_range_is_refused(self):
        source = (ROOT / "config/equity_intraday.toml").read_text()
        source = source.replace("breakout_volume_multiple = 1.5", "breakout_volume_multiple = 0.0")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "equity.toml"
            path.write_text(source)
            with self.assertRaisesRegex(
                ValueError, "invalid range: indicators.breakout_volume_multiple"
            ):
                equity_intraday.load_config(path)

    def test_short_side_requires_explicit_inventory_support(self):
        source = (ROOT / "config/equity_intraday.toml").read_text()
        source = source.replace('allowed_sides = ["long"]', 'allowed_sides = ["long", "short"]')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "equity.toml"
            path.write_text(source)
            with self.assertRaisesRegex(ValueError, "short inventory"):
                equity_intraday.load_config(path)


class MorningEligibility(unittest.TestCase):
    def setUp(self):
        self.config = equity_intraday.load_config(ROOT / "config/equity_intraday.toml")

    def test_complete_setup_a_produces_one_paper_signal(self):
        result = evaluate(
            [candidate()], market(), self.config
        )
        self.assertEqual(result["state"], "paper_signal")
        self.assertEqual(len(result["signals"]), 1)
        signal = result["signals"][0]
        self.assertEqual(signal["setup"], "A")
        self.assertEqual(signal["side"], "long")
        self.assertGreater(signal["quantity"], 0)
        self.assertLessEqual(signal["planned_loss_inr"], 250.0)
        self.assertGreaterEqual(signal["net_reward_risk"], 2.0)
        self.assertGreaterEqual(
            abs(signal["target"] - signal["entry"]),
            2.0 * abs(signal["entry"] - signal["stop"]),
        )
        self.assertEqual(signal["exit"]["half_at_r"], 1.5)
        self.assertEqual(signal["exit"]["trail_ema_period"], 9)
        self.assertEqual(signal["exit"]["flat_by"], "15:10")

    def test_setup_b_accepts_a_vwap_ema21_rejection(self):
        result = evaluate(
            [candidate(setup="B")], market(), self.config
        )
        self.assertEqual(result["state"], "paper_signal")
        self.assertEqual(result["signals"][0]["setup"], "B")

    def test_setup_a_requires_full_vwap_ema_alignment(self):
        self.assertTrue(equity_intraday._aligned("long", 105.0, 104.0, 103.0, 102.0))
        self.assertFalse(equity_intraday._aligned("long", 105.0, 104.0, 104.5, 102.0))
        self.assertFalse(equity_intraday._aligned("long", 103.0, 104.0, 103.0, 102.0))
        self.assertFalse(equity_intraday._aligned("long", 105.0, 104.0, 102.0, 103.0))

    def test_setup_a_requires_an_opening_range_breakout_and_volume(self):
        no_breakout = candles(
            [100.0] * 20 + [100.2],
            [1000.0] * 20 + [6000.0],
            [99.85] * 20 + [99.90],
            [100.35] * 20 + [100.25],
        )
        low_volume = candles(
            [100.0] * 20 + [101.2],
            [1000.0] * 20 + [1400.0],
            [99.85] * 20 + [100.95],
            [100.35] * 20 + [101.40],
        )
        config = copy.deepcopy(self.config)
        config["setup_b"]["enabled"] = False
        for series in (no_breakout, low_volume):
            with self.subTest(series=series[-1].close):
                result = evaluate(
                    [candidate(series=series)], market(), config
                )
                self.assertEqual(result["state"], "no_trade")
                self.assertIn("no_setup", result["rejected"][0]["reasons"])

    def test_setup_b_cutoff_is_strictly_before_1400(self):
        before = setup_b_candles_until(13, 55)
        at_cutoff = setup_b_candles_until(14, 0)
        before_result = evaluate(
            [candidate(
                setup="B",
                series=before,
                quote_at=START.replace(hour=13, minute=55),
            )],
            replace(
                market(),
                at=START.replace(hour=13, minute=55),
                nifty_candles=nifty_candles(len(before)),
            ),
            self.config,
        )
        cutoff_result = evaluate(
            [candidate(
                setup="B",
                series=at_cutoff,
                quote_at=START.replace(hour=14, minute=0),
            )],
            replace(
                market(),
                at=START.replace(hour=14, minute=0),
                nifty_candles=nifty_candles(len(at_cutoff)),
            ),
            self.config,
        )
        self.assertEqual(before_result["state"], "paper_signal")
        self.assertEqual(cutoff_result["state"], "no_trade")
        self.assertIn("no_setup", cutoff_result["rejected"][0]["reasons"])

    def test_missing_quote_is_unavailable_not_zero(self):
        broken = replace(candidate(), bid=None)
        result = evaluate([broken], market(), self.config)
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["signals"], [])
        self.assertIn("bid_ask", result["missing_fields"])

    def test_every_missing_candidate_input_is_unavailable(self):
        cases = (
            ("average_turnover_inr", None, "average_turnover"),
            ("average_turnover_sessions", 19, "average_turnover_sessions"),
            ("bid", None, "bid_ask"),
            ("ask", None, "bid_ask"),
            ("gap_pct", None, "gap"),
            ("catalyst_known", None, "catalyst_status"),
            ("fo_banned", None, "fo_ban_status"),
            ("near_circuit", None, "circuit_status"),
            ("results_today", None, "results_calendar"),
            ("result_is_catalyst", None, "result_catalyst_status"),
            ("pre_open_volume", None, "pre_open_volume"),
            ("relative_volume", None, "relative_volume"),
            ("quote_at", None, "quote_timestamp"),
            ("candles", (), "five_minute_candles"),
        )
        for field, value, missing in cases:
            with self.subTest(field=field):
                broken = replace(candidate(), **{field: value})
                result = evaluate(
                    [broken], market(), self.config
                )
                self.assertEqual(result["state"], "unavailable")
                self.assertIn(missing, result["missing_fields"])
                self.assertEqual(result["signals"], [])

    def test_every_missing_market_input_is_unavailable(self):
        cases = (
            (replace(market(), nifty_previous_close=None), "nifty_previous_close"),
            (replace(market(), nifty_candles=()), "five_minute_candles"),
            (replace(market(), vix=None), "india_vix"),
            (replace(market(), previous_vix=None), "previous_india_vix"),
            (replace(market(), macro_event=None), "macro_event_calendar"),
            (replace(market(), monthly_expiry=None), "expiry_calendar"),
            (replace(market(), universe_complete=None), "universe_members"),
            (replace(market(), universe_complete=False), "universe_members"),
            (replace(market(), universe_members=()), "universe_members"),
            (replace(market(), universe_date=None), "universe_date"),
            (
                replace(market(), universe_date=START.date() - timedelta(days=1)),
                "universe_date",
            ),
            (
                replace(market(), universe_members=(("NIFTY 50", "ABC"),)),
                "universe_members",
            ),
            (
                replace(market(), at=START.replace(tzinfo=None)),
                "as_of_timezone",
            ),
        )
        for context, missing in cases:
            with self.subTest(missing=missing):
                result = evaluate(
                    [candidate()], context, self.config
                )
                self.assertEqual(result["state"], "unavailable")
                self.assertIn(missing, result["missing_fields"])
                self.assertEqual(result["signals"], [])

    def test_constituent_membership_and_index_label_are_enforced(self):
        unknown = evaluate(
            [candidate("UNKNOWN")], market(), self.config
        )
        self.assertEqual(unknown["state"], "no_trade")
        self.assertIn("outside_universe", unknown["rejected"][0]["reasons"])

        wrong_index = evaluate(
            [candidate(index="NIFTY NEXT 50")], market(), self.config
        )
        self.assertEqual(wrong_index["state"], "no_trade")
        self.assertIn(
            "universe_index_mismatch", wrong_index["rejected"][0]["reasons"]
        )

    def test_duplicate_candidate_symbols_produce_one_signal(self):
        result = evaluate(
            [candidate("ABC"), candidate("ABC")], market(), self.config
        )
        self.assertEqual(result["state"], "paper_signal")
        self.assertEqual(len(result["signals"]), 1)
        self.assertIn("duplicate_symbol", result["rejected"][0]["reasons"])

    def test_actual_quote_time_blocks_a_delayed_setup_b_entry(self):
        series = setup_b_candles_until(13, 55)
        result = evaluate(
            [candidate(
                setup="B",
                series=series,
                quote_at=START.replace(hour=14, minute=2),
            )],
            replace(
                market(),
                at=START.replace(hour=14, minute=2),
                nifty_candles=nifty_candles(len(series) + 1),
            ),
            self.config,
        )
        self.assertEqual(result["state"], "no_trade")
        self.assertIn("no_setup", result["rejected"][0]["reasons"])

    def test_quote_time_must_not_be_in_the_future(self):
        result = evaluate(
            [candidate(quote_at=START.replace(hour=11, minute=6))],
            market(),
            self.config,
        )
        self.assertEqual(result["state"], "unavailable")
        self.assertIn("quote_timestamp_future", result["missing_fields"])

    def test_stale_quote_is_unavailable(self):
        result = evaluate(
            [candidate(quote_at=START.replace(hour=10, minute=50))],
            market(),
            self.config,
        )
        self.assertEqual(result["state"], "unavailable")
        self.assertIn("stale_quote", result["missing_fields"])

    def test_cooldown_uses_the_actual_entry_time(self):
        state = equity_intraday.RiskState.for_session(START.date())
        state.last_exits = {
            "ABC": {
                "side": "long",
                "at": START.replace(hour=11, minute=4).isoformat(),
            }
        }
        result = evaluate(
            [candidate()], market(), self.config, state
        )
        self.assertEqual(result["state"], "no_trade")
        self.assertIn(
            "same_side_reentry_cooldown", result["rejected"][0]["reasons"]
        )

    def test_low_turnover_is_rejected(self):
        broken = replace(candidate(), average_turnover_inr=100_000_000.0)
        result = evaluate([broken], market(), self.config)
        self.assertEqual(result["state"], "no_trade")
        self.assertIn("average_turnover_too_low", result["rejected"][0]["reasons"])

    def test_wide_spread_is_rejected(self):
        broken = replace(candidate(), bid=99.0, ask=100.0)
        result = evaluate([broken], market(), self.config)
        self.assertIn("bid_ask_spread_too_wide", result["rejected"][0]["reasons"])

    def test_gap_outside_half_to_three_percent_is_rejected(self):
        broken = replace(candidate(), gap_pct=3.5)
        result = evaluate([broken], market(), self.config)
        self.assertIn("gap_too_large", result["rejected"][0]["reasons"])

    def test_unknown_catalyst_is_rejected(self):
        broken = replace(candidate(), catalyst_known=None)
        result = evaluate([broken], market(), self.config)
        self.assertEqual(result["state"], "unavailable")
        self.assertIn("catalyst_status", result["missing_fields"])

    def test_fo_ban_near_circuit_and_results_are_rejected(self):
        for field, reason in (
            ("fo_banned", "fo_banned"),
            ("near_circuit", "near_circuit"),
            ("results_today", "same_day_results"),
        ):
            with self.subTest(field=field):
                broken = replace(candidate(), **{field: True})
                result = evaluate([broken], market(), self.config)
                self.assertIn(reason, result["rejected"][0]["reasons"])

    def test_ranking_uses_gap_then_preopen_then_relative_volume(self):
        candidates = [
            replace(candidate("LOW"), gap_pct=1.0),
            replace(candidate("HIGH"), gap_pct=2.0),
            replace(candidate("MID"), gap_pct=1.5),
        ]
        result = evaluate(candidates, market(), self.config)
        self.assertEqual(
            [signal["symbol"] for signal in result["signals"]],
            ["HIGH", "MID", "LOW"],
        )

    def test_setup_a_cannot_enter_after_1445(self):
        late = replace(
            candidate(
                series=late_setup_a_candles(),
                quote_at=START.replace(hour=14, minute=50),
            ),
            bid=99.99,
            ask=100.01,
        )
        context = replace(
            market(),
            at=START.replace(hour=14, minute=50),
            nifty_candles=late_nifty_candles(),
        )
        result = evaluate([late], context, self.config)
        self.assertEqual(result["state"], "no_trade")
        self.assertIn("no_setup", result["rejected"][0]["reasons"])

    def test_setup_b_cannot_enter_at_or_after_1400(self):
        late = replace(
            candidate(
                setup="B",
                series=late_setup_b_candles(),
                quote_at=START.replace(hour=14, minute=50),
            ),
            bid=100.29,
            ask=100.31,
        )
        context = replace(
            market(),
            at=START.replace(hour=14, minute=50),
            nifty_candles=late_nifty_candles(),
        )
        result = evaluate([late], context, self.config)
        self.assertEqual(result["state"], "no_trade")
        self.assertIn("no_setup", result["rejected"][0]["reasons"])

    def test_market_event_vix_range_and_expiry_block_the_session(self):
        cases = (
            (replace(market(), macro_event=True), "macro_event"),
            (replace(market(), monthly_expiry=True), "monthly_expiry"),
            (replace(market(), vix=21.0), "vix_above_limit"),
            (replace(market(), vix=16.6, previous_vix=15.0), "vix_jump"),
        )
        for context, reason in cases:
            with self.subTest(reason=reason):
                result = evaluate([candidate()], context, self.config)
                self.assertEqual(result["state"], "no_trade")
                self.assertIn(reason, result["reason"])


class StopTargetAndRisk(unittest.TestCase):
    def setUp(self):
        self.config = equity_intraday.load_config(ROOT / "config/equity_intraday.toml")

    def test_structural_stop_is_used_when_it_is_inside_the_cap(self):
        item = candidate()
        reading = equity_intraday._candidate_reading(item, self.config)
        market_reading = equity_intraday._market_reading(market(), self.config)
        signal = equity_intraday._signal(item, reading, market_reading, self.config)
        plan = equity_intraday._build_plan(item, signal, self.config)
        self.assertEqual(plan["stop_source"], "structural")
        self.assertLessEqual(
            abs(plan["entry_fill"] - plan["stop"]),
            plan["entry_fill"] * 0.006,
        )

    def test_stop_must_be_on_the_loss_side_of_entry(self):
        item = candidate()
        reading = equity_intraday._candidate_reading(item, self.config)
        market_reading = equity_intraday._market_reading(market(), self.config)
        signal = equity_intraday._signal(item, reading, market_reading, self.config)
        signal["structural_stop"] = signal["entry_price"] + 1.0
        signal["atr"] = 100.0
        plan = equity_intraday._build_plan(item, signal, self.config)
        self.assertIsNone(plan)

    def test_exit_settles_half_at_1_5r_then_the_remainder_at_target(self):
        item = candidate()
        reading = equity_intraday._candidate_reading(item, self.config)
        market_reading = equity_intraday._market_reading(market(), self.config)
        signal = equity_intraday._signal(item, reading, market_reading, self.config)
        plan = equity_intraday._build_plan(item, signal, self.config)
        sizing = equity_intraday._size(plan, self.config)
        future = continuation_candles(
            [
                (101.30, 101.60, 101.10, 101.40),
                (101.40, 102.00, 101.10, 101.80),
                (101.80, 103.10, 101.70, 103.00),
            ],
        )
        result = equity_intraday.evaluate_equity_exit(
            plan,
            sizing["quantity"],
            setup_a_candles() + future,
            self.config,
            equity_intraday._rates(self.config),
            START.replace(hour=11, minute=15),
        )
        self.assertEqual(result["state"], "closed")
        self.assertEqual(result["reasons"], ["half_at_1_5r", "target"])
        self.assertEqual(len(result["legs"]), 2)
        self.assertEqual(
            sum(leg["quantity"] for leg in result["legs"]),
            sizing["quantity"],
        )

    def test_exit_uses_the_stop_before_a_same_bar_target(self):
        item = candidate()
        reading = equity_intraday._candidate_reading(item, self.config)
        market_reading = equity_intraday._market_reading(market(), self.config)
        signal = equity_intraday._signal(item, reading, market_reading, self.config)
        plan = equity_intraday._build_plan(item, signal, self.config)
        sizing = equity_intraday._size(plan, self.config)
        future = continuation_candles([
            (101.30, 101.60, 101.10, 101.40),
            (101.40, 102.50, 100.50, 101.00),
        ])
        result = equity_intraday.evaluate_equity_exit(
            plan,
            sizing["quantity"],
            setup_a_candles() + future,
            self.config,
            equity_intraday._rates(self.config),
            START.replace(hour=11, minute=10),
        )
        self.assertEqual(result["state"], "closed")
        self.assertEqual(result["reasons"], ["stop"])
        self.assertLess(result["net_pnl_inr"], 0.0)

    def test_exit_fills_a_gap_through_the_stop_at_the_open(self):
        item = candidate()
        reading = equity_intraday._candidate_reading(item, self.config)
        market_reading = equity_intraday._market_reading(market(), self.config)
        signal = equity_intraday._signal(item, reading, market_reading, self.config)
        plan = equity_intraday._build_plan(item, signal, self.config)
        sizing = equity_intraday._size(plan, self.config)
        future = continuation_candles([
            (101.30, 101.60, 101.10, 101.40),
            (100.50, 101.60, 100.40, 101.00),
        ])
        result = equity_intraday.evaluate_equity_exit(
            plan,
            sizing["quantity"],
            setup_a_candles() + future,
            self.config,
            equity_intraday._rates(self.config),
            START.replace(hour=11, minute=10),
        )
        self.assertEqual(result["state"], "closed")
        self.assertEqual(result["reasons"], ["stop"])
        self.assertEqual(result["legs"][0]["price"], 100.50)

    def test_exit_rejects_a_malformed_plan(self):
        result = equity_intraday.evaluate_equity_exit(
            {"side": "long"},
            2,
            setup_a_candles(),
            self.config,
            equity_intraday._rates(self.config),
            START.replace(hour=11, minute=10),
        )
        self.assertEqual(result["state"], "unavailable")
        self.assertIn("invalid_exit_plan", result["reason"])

    def test_exit_is_flat_by_1510(self):
        item = candidate()
        reading = equity_intraday._candidate_reading(item, self.config)
        market_reading = equity_intraday._market_reading(market(), self.config)
        signal = equity_intraday._signal(item, reading, market_reading, self.config)
        plan = equity_intraday._build_plan(item, signal, self.config)
        sizing = equity_intraday._size(plan, self.config)
        future = continuation_candles(
            [(101.50, 101.60, 101.40, 101.50)] * 50
        )
        result = equity_intraday.evaluate_equity_exit(
            plan,
            sizing["quantity"],
            setup_a_candles() + future,
            self.config,
            equity_intraday._rates(self.config),
            START.replace(hour=15, minute=15),
        )
        self.assertEqual(result["state"], "closed")
        self.assertEqual(result["reasons"], ["flat_by"])
        self.assertLessEqual(
            datetime.fromisoformat(result["exited_at"]).time(),
            datetime.strptime("15:10", "%H:%M").time(),
        )

    def test_wide_structure_falls_back_to_capped_atr(self):
        item = candidate()
        reading = equity_intraday._candidate_reading(item, self.config)
        market_reading = equity_intraday._market_reading(market(), self.config)
        signal = equity_intraday._signal(item, reading, market_reading, self.config)
        signal["structural_stop"] = 90.0
        plan = equity_intraday._build_plan(item, signal, self.config)
        self.assertEqual(plan["stop_source"], "atr")
        self.assertLessEqual(
            abs(plan["entry_fill"] - plan["stop"]),
            plan["entry_fill"] * 0.006,
        )

    def test_remaining_daily_capacity_limits_new_signals(self):
        candidates = [
            candidate("ONE"), candidate("TWO"), candidate("THREE")
        ]
        state = equity_intraday.RiskState.for_session(START.date())
        state.trades_today = 2
        result = evaluate(
            candidates,
            market(),
            self.config,
            state,
        )
        self.assertEqual(result["state"], "paper_signal")
        self.assertEqual(len(result["signals"]), 1)

        full_state = equity_intraday.RiskState.for_session(START.date())
        full_state.trades_today = 3
        full = evaluate(
            candidates,
            market(),
            self.config,
            full_state,
        )
        self.assertEqual(full["state"], "no_trade")
        self.assertEqual(full["reason"], ["max_trades_per_day"])

    def test_short_signals_require_symbol_level_inventory(self):
        config = copy.deepcopy(self.config)
        config["mode"]["allowed_sides"] = ["long", "short"]
        config["mode"]["short_inventory_supported"] = True
        short = replace(candidate(gap=-1.0), available_inventory=None)
        reading = equity_intraday._candidate_reading(
            short, config, market().at
        )
        self.assertIn("available_inventory", reading["missing"])

    def test_closed_trade_resets_the_consecutive_loss_streak(self):
        state = equity_intraday.RiskState()
        state.record_fill(symbol="ABC", side="long", at=START.replace(hour=10, minute=0))
        state.record_closed_trade(
            symbol="ABC",
            side="long",
            at=START.replace(hour=10, minute=0),
            net_pnl_inr=-100.0,
        )
        state.record_fill(symbol="DEF", side="long", at=START.replace(hour=10, minute=5))
        state.record_closed_trade(
            symbol="DEF",
            side="long",
            at=START.replace(hour=10, minute=5),
            net_pnl_inr=-100.0,
        )
        self.assertEqual(state.consecutive_losses, 2)
        state.record_fill(symbol="GHI", side="long", at=START.replace(hour=10, minute=10))
        state.record_closed_trade(
            symbol="GHI",
            side="long",
            at=START.replace(hour=10, minute=10),
            net_pnl_inr=25.0,
        )
        self.assertEqual(state.consecutive_losses, 0)
        self.assertEqual(state.trades_today, 3)
        self.assertEqual(state.daily_pnl_inr, -175.0)
        self.assertEqual(state.weekly_pnl_inr, -175.0)

    def test_invalid_risk_state_is_unavailable(self):
        state = equity_intraday.RiskState.for_session(START.date())
        state.daily_pnl_inr = float("nan")
        result = evaluate(
            [candidate()],
            market(),
            self.config,
            state,
        )
        self.assertEqual(result["state"], "unavailable")
        self.assertIn("daily_pnl_inr", result["missing_fields"])

    def test_invalid_exit_history_is_unavailable(self):
        state = equity_intraday.RiskState.for_session(START.date())
        state.last_exits = {"ABC": {"side": "long", "at": "not-a-time"}}
        result = evaluate([candidate()], market(), self.config, state)
        self.assertEqual(result["state"], "unavailable")
        self.assertIn("last_exits", result["missing_fields"])

    def test_risk_state_must_match_the_market_session(self):
        state = equity_intraday.RiskState.for_session(
            START.date() - timedelta(days=1)
        )
        result = evaluate([candidate()], market(), self.config, state)
        self.assertEqual(result["state"], "unavailable")
        self.assertIn("risk_session_date", result["missing_fields"])

    def test_every_risk_cap_can_refuse_a_new_trade(self):
        state = equity_intraday.RiskState(
            trades_today=3,
            consecutive_losses=2,
            daily_pnl_inr=500.0,
            weekly_pnl_inr=-1500.0,
            open_symbols={"ABC"},
            last_exits={"ABC": {"side": "long", "at": START.replace(hour=10, minute=50).isoformat()}},
        )
        reasons = equity_intraday._risk_reasons(
            state, candidate(), "long", START.replace(hour=10, minute=55), self.config
        )
        for reason in (
            "max_trades_per_day",
            "stop_after_two_losses",
            "daily_profit_ceiling",
            "weekly_loss_stop",
            "no_averaging_down",
            "same_side_reentry_cooldown",
        ):
            self.assertIn(reason, reasons)

    def test_one_consecutive_loss_does_not_stop_the_next_trade(self):
        state = equity_intraday.RiskState(consecutive_losses=1)
        reasons = equity_intraday._risk_reasons(
            state, candidate(), "long", START.replace(hour=10, minute=55), self.config
        )
        self.assertNotIn("stop_after_two_losses", reasons)

    def test_unknown_same_side_exit_time_fails_closed(self):
        state = equity_intraday.RiskState(
            last_exits={"ABC": {"side": "long", "at": "not-a-time"}}
        )
        reasons = equity_intraday._risk_reasons(
            state, candidate(), "long", START.replace(hour=10, minute=55), self.config
        )
        self.assertIn("same_side_reentry_status_unavailable", reasons)

    def test_daily_loss_ceiling_also_blocks(self):
        state = equity_intraday.RiskState(daily_pnl_inr=-500.0)
        reasons = equity_intraday._risk_reasons(
            state, candidate(), "long", START.replace(hour=10, minute=55), self.config
        )
        self.assertIn("daily_loss_stop", reasons)

    def test_target_is_raised_only_until_net_reward_risk_reaches_two(self):
        result = evaluate(
            [candidate()], market(), self.config
        )
        signal = result["signals"][0]
        price_risk = abs(signal["entry"] - signal["stop"])
        self.assertGreater(abs(signal["target"] - signal["entry"]), 2.0 * price_risk)
        self.assertGreaterEqual(signal["net_reward_risk"], 2.0)
        self.assertLess(signal["net_reward_risk"], 2.000001)

    def test_reward_risk_uses_the_half_then_remainder_exit(self):
        result = evaluate([candidate()], market(), self.config)
        signal = result["signals"][0]
        price_risk = abs(signal["entry"] - signal["stop"])
        half_price = signal["entry"] + 1.5 * price_risk
        half_fill = equity_intraday._fill_at_exit(
            half_price, "long", self.config["charges"]["slippage_bps"]
        )
        target_fill = equity_intraday._fill_at_exit(
            signal["target"], "long", self.config["charges"]["slippage_bps"]
        )
        half_quantity = signal["quantity"] // 2
        exit_fills = [
            (half_fill, half_quantity),
            (target_fill, signal["quantity"] - half_quantity),
        ]
        charges = equity_intraday.ledger.equity_settlement_charges(
            signal["entry"],
            signal["quantity"],
            exit_fills,
            equity_intraday._rates(self.config),
        )
        gross = sum(
            (fill - signal["entry"]) * quantity
            for fill, quantity in exit_fills
        )
        self.assertAlmostEqual(
            signal["net_reward_at_target_inr"], gross - charges["total"]
        )

    def test_notional_target_cannot_override_the_loss_budget(self):
        config = copy.deepcopy(self.config)
        config["capital"]["target_notional_inr"] = 1_000_000.0
        result = evaluate([candidate()], market(), config)
        self.assertEqual(result["state"], "paper_signal")
        signal = result["signals"][0]
        self.assertLessEqual(signal["planned_loss_inr"], 250.0)
        self.assertLess(signal["notional_inr"], 1_000_000.0)


class EvidenceSummary(unittest.TestCase):
    def setUp(self):
        self.config = equity_intraday.load_config(ROOT / "config/equity_intraday.toml")

    def test_empty_evidence_has_no_expectancy(self):
        summary = equity_intraday.summarize_evidence([], self.config)
        self.assertEqual(summary["trading_days"], 0)
        self.assertIsNone(summary["net_expectancy"])
        self.assertFalse(summary["research_gate_passed"])
        self.assertFalse(summary["live_trading_enabled"])

    def test_unavailable_metrics_stay_null_instead_of_zero(self):
        rows = [
            {
                "date": "2026-12-10",
                "generated_at": "2026-12-10T10:00:00+05:30",
                "metrics": {
                    "closed_trades": None,
                    "net_pnl_inr": None,
                    "net_expectancy": None,
                },
            }
        ]
        summary = equity_intraday.summarize_evidence(rows, self.config)
        self.assertFalse(summary["metrics_complete"])
        self.assertIsNone(summary["closed_trades"])
        self.assertIsNone(summary["net_pnl_inr"])
        self.assertIsNone(summary["net_expectancy"])
        self.assertFalse(summary["research_gate_passed"])

    def test_later_unavailable_snapshot_preserves_known_same_day_metrics(self):
        rows = [
            {
                "date": "2026-12-10",
                "generated_at": "2026-12-10T10:00:00+05:30",
                "metrics": {"closed_trades": 1, "net_pnl_inr": 100.0},
            },
            {
                "date": "2026-12-10",
                "generated_at": "2026-12-10T11:00:00+05:30",
                "metrics": {
                    "closed_trades": None,
                    "net_pnl_inr": None,
                    "net_expectancy": None,
                },
            },
        ]
        summary = equity_intraday.summarize_evidence(rows, self.config)
        self.assertTrue(summary["metrics_complete"])
        self.assertEqual(summary["closed_trades"], 1)
        self.assertEqual(summary["net_pnl_inr"], 100.0)

    def test_research_gate_uses_calendar_window_but_never_enables_live(self):
        rows = [
            {
                "date": "2026-09-10",
                "generated_at": "2026-09-10T15:30:00+05:30",
                "metrics": {"closed_trades": 30, "net_pnl_inr": 3000.0},
            },
            {
                "date": "2026-12-10",
                "generated_at": "2026-12-10T15:30:00+05:30",
                "metrics": {"closed_trades": 0, "net_pnl_inr": 0.0},
            },
        ]
        summary = equity_intraday.summarize_evidence(rows, self.config)
        self.assertGreaterEqual(summary["evidence_window_days"], 90)
        self.assertTrue(summary["research_gate_passed"])
        self.assertFalse(summary["live_trading_enabled"])
        self.assertEqual(
            summary["verdict"], "paper_gate_passed_still_no_live_path"
        )

    def test_non_finite_evidence_cannot_pass_the_research_gate(self):
        rows = [
            {
                "date": "2026-09-10",
                "generated_at": "2026-09-10T15:30:00+05:30",
                "metrics": {
                    "closed_trades": 30,
                    "net_pnl_inr": float("inf"),
                },
            },
            {
                "date": "2026-12-10",
                "generated_at": "2026-12-10T15:30:00+05:30",
                "metrics": {"closed_trades": 0, "net_pnl_inr": 0.0},
            },
        ]
        summary = equity_intraday.summarize_evidence(rows, self.config)
        self.assertFalse(summary["metrics_complete"])
        self.assertIsNone(summary["net_pnl_inr"])
        self.assertFalse(summary["research_gate_passed"])

    def test_latest_append_for_a_date_replaces_only_the_derived_summary(self):
        rows = [
            {"date": "2026-12-10", "generated_at": "2026-12-10T10:00:00+05:30",
             "metrics": {"closed_trades": 1, "net_pnl_inr": 100.0}},
            {"date": "2026-12-10", "generated_at": "2026-12-10T11:00:00+05:30",
             "metrics": {"closed_trades": 2, "net_pnl_inr": 200.0}},
        ]
        summary = equity_intraday.summarize_evidence(rows, self.config)
        self.assertEqual(summary["trading_days"], 1)
        self.assertEqual(summary["closed_trades"], 2)
        self.assertEqual(summary["net_pnl_inr"], 200.0)


if __name__ == "__main__":
    unittest.main()
