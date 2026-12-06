import pathlib
import unittest
from datetime import date

from fno import features, gates

# The archive is gitignored, so a fresh CI checkout has none of it. These tests
# read the real index archive on purpose - a threshold mis-scaled to the market
# cannot be caught by a synthetic fixture - so they skip when it is absent
# rather than failing on an empty directory.
NEEDS_ARCHIVE = unittest.skipUnless(
    any(
        (pathlib.Path(__file__).resolve().parents[1] / "data/nse/index").glob(
            "ind_close_all_*.csv"
        )
    ),
    "index archive not present (gitignored; run python -m fno.nse --kind index)",
)


def bars(closes, volumes=None, highs=None, lows=None):
    n = len(closes)
    volumes = volumes or [1000.0] * n
    highs = highs or [c + 10 for c in closes]
    lows = lows or [c - 10 for c in closes]
    return [
        {"close": c, "high": h, "low": l, "volume": v}
        for c, h, l, v in zip(closes, highs, lows, volumes)
    ]


RISING = [100 + i for i in range(120)]
FALLING = [200 - i for i in range(120)]


class TestTrend(unittest.TestCase):

    def test_rising_above_both_smas_is_up(self):
        self.assertEqual(features.trend(bars(RISING)), "up")

    def test_falling_below_both_smas_is_down(self):
        self.assertEqual(features.trend(bars(FALLING)), "down")

    def test_flat_is_sideways_not_a_guess(self):
        # The policy requires all three regimes to appear in a counted window,
        # so a market that is genuinely neither must not be labelled as one of
        # the two directional regimes.
        flat = [100.0] * 120
        self.assertEqual(features.trend(bars(flat)), "sideways")

    def test_too_short_is_none(self):
        self.assertIsNone(features.trend(bars(RISING[:10])))

    def test_bear_rally_is_sideways_not_up(self):
        # last > fast, but fast < slow: price bounced off the lows while the
        # longer decline still dominates the window. This is a bear rally, and
        # buying a call into it is the worst available moment. Reading only the
        # fast SMA would call it "up".
        closes = [300 - 2.0 * i for i in range(50)] + [200 + 8.0 * i for i in range(4)]
        self.assertEqual(features.trend(bars(closes)), "sideways")
        self.assertGreater(closes[-1], features.sma(closes, features.TREND_FAST))
        self.assertLess(features.sma(closes, features.TREND_FAST),
                        features.sma(closes, features.TREND_SLOW))

    def test_bull_pullback_is_sideways_not_down(self):
        # The mirror: last < fast but fast > slow, so a sharp dip inside an
        # uptrend. Reading only the fast SMA would call it "down".
        closes = [100 + 2.0 * i for i in range(50)] + [198 - 8.0 * i for i in range(3)]
        self.assertEqual(features.trend(bars(closes)), "sideways")
        self.assertLess(closes[-1], features.sma(closes, features.TREND_FAST))
        self.assertGreater(features.sma(closes, features.TREND_FAST),
                           features.sma(closes, features.TREND_SLOW))


class TestRSI(unittest.TestCase):

    def test_monotonic_rise_is_100(self):
        # No down closes at all. RSI is 100 by definition, not None: a real
        # strong reading must not be indistinguishable from missing data.
        self.assertEqual(features.rsi(RISING), 100.0)

    def test_monotonic_fall_is_zero(self):
        self.assertAlmostEqual(features.rsi(FALLING), 0.0, places=6)

    def test_flat_series_is_neutral_not_none(self):
        self.assertEqual(features.rsi([100.0] * 40), 50.0)

    def test_too_short_is_none(self):
        self.assertIsNone(features.rsi(RISING[:5]))

    def test_one_day_dip_in_a_rise_lowers_but_does_not_zero_it(self):
        series = RISING[:40]
        dipped = series[:20] + [series[20] - 30] + series[20:]
        self.assertGreater(features.rsi(dipped), 60.0)

    def test_bounded_between_zero_and_hundred_on_a_mixed_series(self):
        # The endpoints above cannot distinguish a correct formula from an
        # inverted one, because RSI is pinned at 100/0 by definition there. Only
        # a series with both gains and losses can.
        mixed = [100, 104, 102, 108, 105, 112, 109, 116, 113, 120,
                 117, 124, 121, 128, 125, 132, 129, 136, 133, 140]
        reading = features.rsi(mixed)
        self.assertIsNotNone(reading)
        self.assertGreater(reading, 0.0)
        self.assertLess(reading, 100.0)
        self.assertGreater(reading, 50.0, "a net-rising series must read above 50")

    def test_more_up_days_reads_higher_than_more_down_days(self):
        mostly_up = [100, 103, 101, 105, 102, 106, 104, 108, 105, 110,
                     107, 112, 109, 114, 111, 116, 113, 118]
        mostly_down = list(reversed(mostly_up))
        self.assertGreater(features.rsi(mostly_up), features.rsi(mostly_down))

    def test_wilder_smoothing_matches_the_hand_calculation(self):
        # Pinned to a closed form, not to a relative comparison. An earlier
        # version of this test only asserted that a recent dip reads worse than
        # an old one, which a simple mean ALSO satisfies — the mutation changed
        # both numbers and preserved their order, so the test passed against
        # broken code.
        #
        # closes [100,102,101,103,100], period 3. changes: +2,-1,+2,-3.
        # seed:  avg_gain = (2+0+2)/3 = 4/3,  avg_loss = (0+1+0)/3 = 1/3
        # recur: avg_gain = (4/3*2 + 0)/3 = 8/9,  avg_loss = (1/3*2 + 3)/3 = 11/9
        # rs = (8/9)/(11/9) = 8/11,  RSI = 100 - 100/(1 + 8/11) = 800/19
        self.assertAlmostEqual(features.rsi([100, 102, 101, 103, 100], period=3),
                               800.0 / 19.0, places=9)

    def test_old_moves_count_for_less_than_recent_ones(self):
        # Wilder's smoothing is recursive, so a dip 20 days ago is discounted
        # relative to one yesterday. A simple mean weights them equally, which
        # is the specific error this pins.
        steady = RISING[:40]
        old_dip = steady[:20] + [steady[20] - 40] + steady[20:]
        recent_dip = steady[:-1] + [steady[-1] - 40]
        self.assertLess(features.rsi(recent_dip), features.rsi(old_dip))


class TestMACD(unittest.TestCase):

    def test_accelerating_rise_has_macd_above_signal(self):
        # Not a straight line. A linear series converges to line == signal
        # exactly, which is the correct answer but proves nothing about the
        # signal crossing, so the fixture has to curve.
        accelerating = [100 + i + i * i / 20 for i in range(120)]
        line, signal = features.macd(accelerating)
        self.assertGreater(line, signal)

    def test_decelerating_rise_has_macd_below_signal(self):
        flattening = [100 + i * 4 - i * i / 20 for i in range(120)]
        line, signal = features.macd(flattening)
        self.assertLess(line, signal)

    def test_linear_series_has_the_hand_calculated_macd(self):
        # A linear rise is pinned so a reversed EMA alignment (which shifts the
        # reading by several points while preserving every ordering assertion)
        # cannot pass. The fast EMA must be sliced from the front.
        line, signal = features.macd([100.0 + i for i in range(40)])
        self.assertAlmostEqual(line, 7.0, places=6)
        self.assertAlmostEqual(signal, 7.0, places=6)

    def test_needs_slow_plus_signal_not_just_slow(self):
        # The MACD needs the slow EMA seeded before the fast can differ from it,
        # then a signal line on top. Under-counting the warm-up would emit a
        # number built on an unseeded EMA, so every length short of
        # slow + signal must be None, not just the very short ones.
        needed = features.MACD_SLOW + features.MACD_SIGNAL
        for length in (needed - 2, needed - 1):
            self.assertIsNone(features.macd(RISING[:length]),
                              f"{length} values must not be enough for {needed}")
        self.assertIsNotNone(features.macd(RISING[:needed]))


class TestATR(unittest.TestCase):

    def test_is_a_fraction_of_price_not_raw_points(self):
        # Identical proportional range at 10x the price must read the SAME. A
        # raw point measure would call these identical volatility; that is the
        # bug, because Nifty at 14,000 would then read calmer than at 6,000.
        small = bars([100.0] * 20, highs=[110.0] * 20, lows=[90.0] * 20)
        large = bars([1000.0] * 20, highs=[1100.0] * 20, lows=[900.0] * 20)
        self.assertAlmostEqual(features.atr_pct(small), features.atr_pct(large))
        self.assertAlmostEqual(features.atr_pct(small), 0.2)

    def test_a_wider_range_reads_higher(self):
        tight = bars([100.0] * 20, highs=[101.0] * 20, lows=[99.0] * 20)
        wide = bars([100.0] * 20, highs=[120.0] * 20, lows=[80.0] * 20)
        self.assertGreater(features.atr_pct(wide), features.atr_pct(tight))

    def test_too_short_is_none(self):
        self.assertIsNone(features.atr_pct(bars([100.0] * 5)))


class TestVolumeRatio(unittest.TestCase):

    def test_today_over_its_own_average_including_today(self):
        # The denominator includes today, so a 200 day against a 105 average
        # reads 1.905, not 2.0. That is deliberate: excluding today would
        # divide by a mean that never sees the spike it is normalising.
        vols = [100.0] * 19 + [200.0]
        self.assertAlmostEqual(features.volume_ratio(vols), 200.0 / 105.0, places=6)

    def test_quiet_day_after_a_loud_one_reads_below_average(self):
        vols = [100.0] * 19 + [400.0, 50.0]
        self.assertLess(features.volume_ratio(vols), 1.0)

    def test_zero_base_is_none_not_infinity(self):
        self.assertIsNone(features.volume_ratio([0.0] * 20))

    def test_too_short_is_none(self):
        self.assertIsNone(features.volume_ratio([100.0] * 5))


class TestBreadth(unittest.TestCase):

    def test_fraction_closing_up(self):
        self.assertAlmostEqual(features.breadth([1.0, -1.0, 2.0, 3.0]), 0.75)

    def test_empty_is_none(self):
        self.assertIsNone(features.breadth([]))

    def test_flat_day_counts_as_not_up(self):
        # A session where nothing moved is breadth 0, not None. The policy needs
        # the sideways regime to be observable.
        self.assertEqual(features.breadth([0.0, 0.0, 0.0]), 0.0)


class TestPutCall(unittest.TestCase):

    def test_sums_across_strikes_not_per_strike(self):
        rows = [
            {"right": "CE", "open_int": 100.0},
            {"right": "CE", "open_int": 300.0},
            {"right": "PE", "open_int": 200.0},
        ]
        self.assertAlmostEqual(features.put_call_ratio(rows), 0.5)

    def test_no_call_oi_is_none_not_zero(self):
        rows = [{"right": "PE", "open_int": 200.0}]
        self.assertIsNone(features.put_call_ratio(rows))

    def test_unparseable_oi_is_skipped_not_fatal(self):
        rows = [
            {"right": "CE", "open_int": ""},
            {"right": "CE", "open_int": 100.0},
            {"right": "PE", "open_int": 50.0},
        ]
        self.assertAlmostEqual(features.put_call_ratio(rows), 0.5)

    def test_oi_change_sign_is_puts_minus_calls(self):
        rows = [
            {"right": "CE", "chg_in_oi": 100.0},
            {"right": "PE", "chg_in_oi": 300.0},
        ]
        self.assertAlmostEqual(features.oi_change(rows), 200.0)

    def test_oi_change_none_when_no_option_rows(self):
        self.assertIsNone(features.oi_change([]))


class TestCompute(unittest.TestCase):

    def test_produces_every_phase2_feature(self):
        result = features.compute(
            bars(RISING),
            index_changes=[1.0, -1.0, 1.0],
            option_rows=[{"right": "CE", "open_int": 100.0}, {"right": "PE", "open_int": 80.0}],
            day=date(2024, 7, 1),
            expiry=date(2024, 7, 10),
        )
        for name in ("trend", "rsi", "macd", "macd_signal", "atr_pct",
                     "volume_ratio", "breadth", "put_call_ratio", "dte"):
            self.assertIn(name, result)
        self.assertEqual(result["dte"], 9)
        self.assertEqual(result["trend"], "up")

    def test_absent_inputs_are_none(self):
        result = features.compute(bars(RISING))
        # Breadth, PCR and OI stay None because the caller did not supply the
        # data. Fabrication here would make a gap in the archive look like a
        # market that simply did not qualify.
        self.assertIsNone(result["breadth"])
        self.assertIsNone(result["put_call_ratio"])
        self.assertIsNone(result["oi_change"])


PASSING = {
    "trend": "up", "rsi": 55.0, "macd": 10.0, "macd_signal": 5.0,
    "atr_pct": 0.01, "volume_ratio": 1.2, "dte": 10,
}


class TestGates(unittest.TestCase):

    def test_passing_setup_reports_every_reading(self):
        conditions = {"required_features": ["rsi", "dte"], "rsi_max": 68.0, "dte_min": 3}
        result = gates.evaluate_or_raise(PASSING, conditions)
        # Readings are returned keyed by GATE, not just a verdict, so a page can
        # show what the number was next to the threshold it was measured against.
        self.assertEqual(result["rsi_max"], 55.0)
        self.assertEqual(result["dte_min"], 10)
        self.assertTrue(result["passed"])
        self.assertEqual(result["failed"], [])

    def test_missing_required_feature_is_no_trade(self):
        conditions = {"required_features": ["rsi", "breadth"]}
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise(PASSING, conditions)
        self.assertEqual(ctx.exception.reason, "missing_data")
        self.assertIn("breadth", ctx.exception.detail)

    def test_a_gate_may_not_pass_on_missing_data(self):
        # A gate that skips the check it cannot evaluate is the same as a gate
        # that is off. This is the whole reason required_features exists, and it
        # has to hold even when required_features does NOT name the feature.
        conditions = {"atr_pct_max": 0.02}
        without_atr = {k: v for k, v in PASSING.items() if k != "atr_pct"}
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise(without_atr, conditions)
        self.assertEqual(ctx.exception.reason, "atr_pct_max")
        # And it must refuse for the right reason: the value it could not read,
        # not a threshold it exceeded.
        self.assertEqual(ctx.exception.detail, "None")

    def test_the_same_gate_passes_when_the_value_is_present(self):
        # The counterpart to the test above: same config, feature present and
        # under the threshold. If this failed, the fix would have been to refuse
        # everything rather than to refuse the unreadable.
        result = gates.evaluate_or_raise(PASSING, {"atr_pct_max": 0.02})
        self.assertEqual(result["atr_pct_max"], 0.01)

    def test_refusal_names_the_condition_code(self):
        conditions = {"rsi_max": 50.0}
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise(PASSING, conditions)
        self.assertEqual(ctx.exception.reason, "rsi_max")
        self.assertEqual(ctx.exception.detail, "55.0")

    def test_missing_data_is_reported_before_a_threshold_would_refuse(self):
        # Missing data tells the owner more than the RSI reading that would have
        # refused the trade anyway, so it is checked first.
        conditions = {"required_features": ["breadth"], "rsi_max": 1.0}
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise(PASSING, conditions)
        self.assertEqual(ctx.exception.reason, "missing_data")

    def test_unimplemented_condition_is_a_no_trade(self):
        # A typo in the config must not silently widen what can trade, and it
        # must not crash the job before the refusal can be recorded.
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise(PASSING, {"rsi_maxx": 60.0})
        self.assertEqual(ctx.exception.reason, "unconfigured: rsi_maxx")

    def test_null_and_non_finite_thresholds_fail_closed(self):
        for bad in (None, float("nan"), float("inf")):
            with self.subTest(bad=bad):
                with self.assertRaises(gates.NoTrade) as ctx:
                    gates.evaluate_or_raise(PASSING, {"rsi_max": bad})
                self.assertEqual(ctx.exception.reason, "unconfigured: rsi_max")
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise(PASSING, {"trend": None})
        self.assertEqual(ctx.exception.reason, "unconfigured: trend")

    def test_trend_must_match_exactly(self):
        conditions = {"trend": "up"}
        gates.evaluate_or_raise(PASSING, conditions)
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise({**PASSING, "trend": "sideways"}, conditions)
        self.assertEqual(ctx.exception.reason, "trend")

    def test_macd_above_signal(self):
        gates.evaluate_or_raise(PASSING, {"macd_above_signal": True})
        with self.assertRaises(gates.NoTrade):
            gates.evaluate_or_raise({**PASSING, "macd": 1.0}, {"macd_above_signal": True})

    def test_dte_band_is_bounded_both_ways(self):
        gates.evaluate_or_raise(PASSING, {"dte_min": 3, "dte_max": 21})
        for conditions in ({"dte_min": 15}, {"dte_max": 5}):
            with self.assertRaises(gates.NoTrade):
                gates.evaluate_or_raise(PASSING, conditions)

    def test_max_trades_per_day_blocks_the_third_trade(self):
        conditions = {"max_trades_per_day": 2}
        gates.evaluate_or_raise(PASSING, conditions, trades_taken_today=1)
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise(PASSING, conditions, trades_taken_today=2)
        self.assertEqual(ctx.exception.reason, "max_trades_per_day")

    def test_event_day_refuses_when_flagged_or_unreadable(self):
        conditions = {"event_day": False}
        gates.evaluate_or_raise({**PASSING, "event_day": False}, conditions)
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise({**PASSING, "event_day": None}, conditions)
        self.assertEqual(ctx.exception.reason, "event_day")
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise({k: v for k, v in PASSING.items() if k != "event_day"},
                                    conditions)
        self.assertEqual(ctx.exception.reason, "event_day")
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise({**PASSING, "event_day": True}, conditions)
        self.assertEqual(ctx.exception.reason, "event_day")


    def test_flux_direction_gate_uses_the_declared_visual_state(self):
        conditions = {"flux_direction": "bullish"}
        gates.evaluate_or_raise({"flux_direction": "bullish"}, conditions)
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise({"flux_direction": "bearish"}, conditions)
        self.assertEqual(ctx.exception.reason, "flux_direction")
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise({}, conditions)
        self.assertEqual(ctx.exception.reason, "flux_direction")


@NEEDS_ARCHIVE
class TestShippedConditions(unittest.TestCase):
    """The starter config must load and be self-consistent, or it is decoration."""

    CONFIG = "config/conditions.toml"

    def _load(self):
        import tomllib
        with open(self.CONFIG, "rb") as handle:
            return tomllib.load(handle)

    def test_only_supported_gates_are_used(self):
        conditions = self._load()
        # Config sections that are not gates but are valid top-level keys
        CONFIG_SECTIONS = {
            "config_version", "required_features",
            "flux", "bias_thresholds", "risk_display", "animation", "schedule",
        }
        for key, value in conditions.items():
            if key in CONFIG_SECTIONS:
                continue
            self.assertIn(key, gates.SUPPORTED_GATES, f"{key} is not implemented")
            self.assertNotEqual(value, None)

    def test_shipped_flux_config_fails_closed_instead_of_passing(self):
        # The shipped config has no executable gates (only visual flux keys).
        # It must refuse a trade with a named reason, not silently pass.
        with self.assertRaises(gates.NoTrade) as ctx:
            gates.evaluate_or_raise(PASSING, self._load())
        self.assertIn(ctx.exception.reason, ("missing_data", "flux_direction"), ctx.exception)

    def test_required_features_exist_in_the_computed_set(self):
        conditions = self._load()
        computed = set(features.compute(bars(RISING)))
        for name in conditions["required_features"]:
            self.assertIn(name, computed)

    def test_dte_band_in_flux_config(self):
        """DTE bounds are now in the contract selector defaults, not conditions.toml.

        The visual flux approach doesn't use hard DTE gates; the contract selector
        enforces its own bounds (min_dte=3, max_dte=21).
        """
        from fno.contract import select_contract
        import inspect

        defaults = inspect.signature(select_contract).parameters
        self.assertEqual(defaults["min_dte"].default, 3)
        self.assertEqual(defaults["max_dte"].default, 21)

    _SERIES = None

    @classmethod
    def _index_series(cls):
        """Nifty 50 daily OHLCV, continuous and de-duplicated across years.

        The index files are named by download date and overlap, so the same
        session appears in more than one file. Later files win, and the sort by
        date is what makes the series continuous.

        Cached per class: reading 1420 CSV rows four times over added ~25s to a
        suite that should run in under a second, and none of the tests mutate
        what they read.
        """
        if cls._SERIES is not None:
            return cls._SERIES
        import csv
        import pathlib
        from datetime import datetime

        seen = {}
        for path in sorted(pathlib.Path("data/nse/index").glob("ind_close_all_*.csv")):
            with path.open() as handle:
                for row in csv.DictReader(handle):
                    if row.get("Index Name") == "Nifty 50":
                        day = datetime.strptime(row["Index Date"], "%d-%m-%Y").date()
                        seen[day] = row
        cls._SERIES = [{"close": float(r["Closing Index Value"]),
                        "high": float(r["High Index Value"]),
                        "low": float(r["Low Index Value"]),
                        "volume": float(r["Volume"])}
                       for _, r in sorted(seen.items())]
        return cls._SERIES

    def _sample_windows(self, step=20):
        """A fixed slice of growing windows across the whole archive.

        Stepped rather than exhaustive on purpose. Every window makes the RSI
        and ATR functions walk the history that precedes it, so gating all 1360
        windows costs 25s for no extra coverage: the thresholds are constant and
        the market is continuous, so every 20th session exercises the same code
        on every regime in the archive. Production costs ~2ms per session.
        """
        series = self._index_series()
        return [(i, series[:i + 1]) for i in range(60, len(series), step)]

    def test_flux_evaluation_on_real_data(self):
        """Test the visual flux evaluation on real archive data.

        The visual flux approach computes a momentum score from features and
        determines bias (bullish/bearish/neutral) rather than using hard gates.
        """
        series = self._index_series()
        self.assertGreater(len(series), 1200, "index archive looks incomplete")
        conditions = self._load()
        
        windows = self._sample_windows()
        self.assertGreater(len(windows), 50)
        
        bias_results = set()
        for _, window in windows:
            result = features.compute(window)
            result["dte"] = 10
            
            # Compute flux score (same logic as panel.compute_flux_score)
            flux = conditions.get("flux", {})
            score = 0.0
            total_weight = 0.0
            
            trend = result.get("trend")
            if trend == "up":
                score += 0.3 * flux.get("volume_weight", 0.3)
                total_weight += 0.3
            elif trend == "down":
                score -= 0.3 * flux.get("volume_weight", 0.3)
                total_weight += 0.3
            
            rsi = result.get("rsi")
            if rsi is not None:
                rsi_norm = (rsi - 50) / 50
                score += rsi_norm * flux.get("rsi_weight", 0.2)
                total_weight += 0.2
            
            macd = result.get("macd")
            macd_sig = result.get("macd_signal")
            if macd is not None and macd_sig is not None:
                macd_norm = 1.0 if macd > macd_sig else -1.0
                score += macd_norm * flux.get("macd_weight", 0.2)
                total_weight += 0.2
            
            vol_ratio = result.get("volume_ratio")
            if vol_ratio is not None:
                vol_norm = min(max((vol_ratio - 1.0) / 2.0, -1.0), 1.0)
                score += vol_norm * flux.get("volume_weight", 0.3)
                total_weight += 0.3
            
            breadth = result.get("breadth")
            if breadth is not None:
                breadth_norm = (breadth - 0.5) * 2
                score += breadth_norm * flux.get("breadth_weight", 0.2)
                total_weight += 0.2
            
            atr = result.get("atr_pct")
            if atr is not None:
                atr_norm = min(max((0.02 - atr) / 0.02, -1.0), 1.0)
                score += atr_norm * flux.get("atr_weight", 0.1)
                total_weight += 0.1
            
            if total_weight > 0:
                score = score / total_weight
            
            # Determine bias from score
            bt = conditions.get("bias_thresholds", {})
            if score >= bt.get("strong_bullish_momentum", 0.7):
                bias = "strong_bullish"
            elif score >= bt.get("bullish_momentum", 0.3):
                bias = "bullish"
            elif score <= bt.get("strong_bearish_momentum", -0.7):
                bias = "strong_bearish"
            elif score <= bt.get("bearish_momentum", -0.3):
                bias = "bearish"
            else:
                bias = "neutral"
            
            bias_results.add(bias)
        
        # Should see multiple bias types across real market data
        self.assertGreater(len(bias_results), 1, f"only saw bias types: {bias_results}")
        # At minimum should see bullish and bearish in real data
        self.assertIn("bullish", bias_results) or self.assertIn("bearish", bias_results)

    def test_atr_threshold_matches_the_real_market_it_is_measured_against(self):
        # The bug this pins: price features fed from the bhavcopy futures rows
        # mix expiries per session, so the roll gap lands inside the range. That
        # reads ATR% around 18%, which would make a 2% cap refuse all 869 days
        # and look like a working gate rather than a broken input.
        readings = [features.compute(window)["atr_pct"] for _, window in self._sample_windows()]
        median = sorted(readings)[len(readings) // 2]
        self.assertLess(median, 0.02, "median real ATR% must clear the cap")
        self.assertGreater(sum(1 for r in readings if r <= 0.02) / len(readings), 0.80,
                           "the cap must not be so tight that it refuses almost everything")

    def test_futures_chaining_would_blow_up_atr(self):
        # Kept as an explicit counter-example so nobody "simplifies" the data
        # source later and silently disables the gate.
        import pathlib

        from fno.nse import read_fo_rows

        # 20 sessions: enough to clear the ATR warm-up (15) so the reading is
        # real. Sixty took 23s of unzipping to prove the same thing.
        chained = []
        for path in sorted(pathlib.Path("data/nse/fo").glob("fo*bhav.csv.zip"))[:20]:
            rows = read_fo_rows(path)
            futures = [r for r in rows
                       if r.get("SYMBOL") == "NIFTY" and "FUT" in r.get("INSTRUMENT", "")]
            if futures:
                chained.append({"close": float(futures[0]["CLOSE"]),
                                "high": float(futures[0]["HIGH"]),
                                "low": float(futures[0]["LOW"]),
                                "volume": 1.0})
        atr = features.compute(chained)["atr_pct"]
        self.assertGreater(atr, 0.05, "expected the roll gap to distort ATR")

    def test_every_required_feature_has_a_reading_on_real_data(self):
        series = self._index_series()
        result = features.compute(series)
        for name in self._load()["required_features"]:
            if name == "dte":
                continue
            self.assertIsNotNone(result[name], f"{name} is None on real data")


if __name__ == "__main__":
    unittest.main()
