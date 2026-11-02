"""Tests for the Fyers archive rebuilder.

These tests verify the archive builder's shapes, lot-size handling, and
manifest correctness without making live API calls (they use the measured
payloads from the probe round as fixtures).

Run: python -m pytest tests/test_fyers_archive.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

# project imports
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from fno.fyers_archive import (
    _fyer_candle_to_engine_row,
    _parse_strike,
    _pick_atm_contract,
    _load_lot_timeline,
)  # noqa: E402


class TestStrikeParsing:
    """_parse_strike extracts the numeric strike from a Fyers option symbol."""

    def test_ce_symbol(self):
        assert _parse_strike("NSE:NIFTY26OCT23500CE") == 23500

    def test_pe_symbol(self):
        assert _parse_strike("NSE:NIFTY26OCT23500PE") == 23500

    def test_four_digit_strike(self):
        assert _parse_strike("NSE:NIFTY21JAN22500CE") == 22500

    def test_five_digit_strike(self):
        assert _parse_strike("NSE:NIFTY26OCT22550PE") == 22550


class TestAtmContractSelection:
    """_pick_atm_contract picks the at-the-money contract from a list."""

    def test_picks_ce_when_mid_strike_is_ce(self):
        options = [
            "NSE:NIFTY26OCT23000CE",
            "NSE:NIFTY26OCT23500CE",
            "NSE:NIFTY26OCT24000CE",
        ]
        result = _pick_atm_contract(options)
        assert result is not None
        assert result.endswith("CE")

    def test_picks_pe_when_mid_strike_is_pe(self):
        options = [
            "NSE:NIFTY26OCT23000PE",
            "NSE:NIFTY26OCT23500PE",
            "NSE:NIFTY26OCT24000PE",
        ]
        result = _pick_atm_contract(options)
        assert result is not None
        assert result.endswith("PE")

    def test_empty_options(self):
        assert _pick_atm_contract([]) is None

    def test_no_options(self):
        assert _pick_atm_contract(None) is None


def test_candle_to_engine_row_shape():
    """_transform a Fyers daily candle to the engine's row dict has all expected keys."""
    # epoch for 2026-10-27 00:00 IST
    import datetime as _dt
    IST = _dt.timezone(_dt.timedelta(hours=5, minutes=30))
    ts = int(_dt.datetime(2026, 10, 27, 0, 0, 0, tzinfo=IST).timestamp())
    candle = [
        ts,  # timestamp (epoch)
        53.6,  # open
        55.1,  # high
        37.2,  # low
        44.95,  # close
        9_889_815,  # volume
        9_033_180,  # open_interest
        12.96,  # iv
        0.12,  # delta
        0.0003,  # gamma
        -2.93,  # theta
        12.03,  # vega
    ]
    row = _fyer_candle_to_engine_row(
        candle, strike_str="23500", option_typ="CE", expiry_dt_str="27-Oct-2026"
    )

    expected_keys = {
        "SYMBOL",
        "INSTRUMENT",
        "OPTION_TYP",
        "EXPIRY_DT",
        "STRIKE_PR",
        "OPEN",
        "HIGH",
        "LOW",
        "CLOSE",
        "CONTRACTS",
        "SETTLE_PR",
        "OPEN_INT",
        "CHG_IN_OI",
    }
    assert set(row.keys()) == expected_keys, f"keys mismatch: {set(row.keys())} vs {expected_keys}"
    assert row["SYMBOL"] == "NIFTY"
    assert row["INSTRUMENT"] == "OPTIDX"
    assert row["OPTION_TYP"] == "CE"
    assert row["STRIKE_PR"] == "23500"
    assert row["EXPIRY_DT"] == "27-Oct-2026"
    assert row["OPEN"] == 53.6
    assert row["HIGH"] == 55.1
    assert row["LOW"] == 37.2
    assert row["CLOSE"] == 44.95
    assert row["CONTRACTS"] == 9_033_180
    assert row["SETTLE_PR"] == 44.95
    assert row["OPEN_INT"] == 9_033_180
    # CHG_IN_OI should be an int (0 for a single-candle series)
    assert isinstance(row["CHG_IN_OI"], int)


def test_candle_to_engine_row_with_multi_candle():
    """CHG_IN_OI for a single candle is 0; multi-candle series compute it in rebuild_archive."""
    candle1 = [
        1793039400, 53.6, 55.1, 37.2, 44.95, 9_889_815, 9_033_180, 12.96, 0.12, 0.0003, -2.93, 12.03,
    ]
    candle2 = [
        1793307600, 25.95, 29.0, 14.0, 14.4, 5_842_200, 5_839_740, 14.3, 0.05, 0.0002, -2.26, 4.95,
    ]
    row1 = _fyer_candle_to_engine_row(
        candle1, strike_str="23500", option_typ="CE", expiry_dt_str="27-Oct-2026"
    )
    row2 = _fyer_candle_to_engine_row(
        candle2, strike_str="23500", option_typ="CE", expiry_dt_str="27-Oct-2026"
    )
    # Individual candles always have CHG_IN_OI=0 (the delta is computed across a series)
    assert row1["CHG_IN_OI"] == 0
    assert row2["CHG_IN_OI"] == 0


class TestLotTimeline:
    """The lot-size timeline must cover the full archive window."""

    def test_lot_timeline_contains_post_cutoff_points(self):
        tl = _load_lot_timeline()
        # the bhavcopy timeline ends at 2024-07-05 with lot=25
        # our extra points should extend it
        post_cutoff = [r for r in tl if r["from"] > "2024-07-05"]
        assert len(post_cutoff) > 0, "lot timeline has no entries after 2024-07-05"
        # the last entry should be 65 (from 2025-10-28) or 75 (from 2024-11-20)
        latest = post_cutoff[-1]
        assert latest["lot"] in (65, 75), f"unexpected latest lot {latest['lot']}"
        assert latest["from"] in ("2024-11-20", "2025-10-28")