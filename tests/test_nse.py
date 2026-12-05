import csv
import io
import json
import pathlib
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

from fno import nse
from fno.nse import (
    FO_ARCHIVE_LAST_DAY,
    append_manifest,
    classify_gaps,
    collected_dates,
    expiry_calendar,
    fo_url,
    implied_lot_size,
    index_url,
    load_manifest,
    lot_size_on,
    lot_size_timeline,
    missing_dates,
    read_fo_rows,
)

_FO_HEADER = [
    "INSTRUMENT",
    "SYMBOL",
    "EXPIRY_DT",
    "STRIKE_PR",
    "OPTION_TYP",
    "OPEN",
    "HIGH",
    "LOW",
    "CLOSE",
    "SETTLE_PR",
    "CONTRACTS",
    "VAL_INLAKH",
    "OPEN_INT",
    "CHG_IN_OI",
    "TIMESTAMP",
]


def _fut(symbol, expiry, close, contracts, lot):
    """A futures row whose traded value encodes `lot`, as NSE publishes it."""
    return {
        "INSTRUMENT": f"{symbol}FUT",
        "SYMBOL": symbol,
        "EXPIRY_DT": expiry,
        "STRIKE_PR": "0",
        "OPTION_TYP": "XX",
        "OPEN": str(close),
        "HIGH": str(close),
        "LOW": str(close),
        "CLOSE": str(close),
        "SETTLE_PR": str(close),
        "CONTRACTS": str(contracts),
        "VAL_INLAKH": str(close * contracts * lot / 100000.0),
        "OPEN_INT": "0",
        "CHG_IN_OI": "0",
        "TIMESTAMP": "",
    }


def _write_fo(dest, day, rows, member=None):
    dest.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_FO_HEADER, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    name = f"fo{day.day:02d}{['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][day.month-1]}{day.year}bhav.csv.zip"
    with zipfile.ZipFile(dest / name, "w") as archive:
        archive.writestr(member or f"fo{day.day:02d}{day.month:02d}{day.year}bhav.csv", buf.getvalue())
    return dest / name


class FoUrlTest(unittest.TestCase):
    def test_month_is_three_letter_english_even_after_nine(self):
        # The trap: strftime('%b') is locale-dependent and yields "10" for
        # October on some platforms, producing a 404 forever.
        self.assertIn("/2024/OCT/fo01OCT2024bhav.csv.zip", fo_url(date(2024, 10, 1)))
        self.assertIn("/2024/DEC/fo31DEC2024bhav.csv.zip", fo_url(date(2024, 12, 31)))
        self.assertIn("/2024/JAN/fo09JAN2024bhav.csv.zip", fo_url(date(2024, 1, 9)))

    def test_day_is_zero_padded(self):
        self.assertIn("/fo05JAN2024bhav.csv.zip", fo_url(date(2024, 1, 5)))


class ManifestTest(unittest.TestCase):
    def test_round_trip_and_truncated_final_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.jsonl"
            append_manifest(path, {"date": "2024-01-09", "status": "ok", "bytes": 10})
            append_manifest(path, {"date": "2024-01-10", "status": "missing"})
            with path.open("a", encoding="utf-8") as handle:
                handle.write('{"date": "2024-01-11", "stat')
            records = load_manifest(path)
        self.assertEqual([r["date"] for r in records], ["2024-01-09", "2024-01-10"])
        self.assertEqual(json.loads(json.dumps(records[0]))["bytes"], 10)

    def test_only_ok_and_cached_count_as_collected(self):
        records = [
            {"date": "2024-01-09", "status": "ok"},
            {"date": "2024-01-10", "status": "cached"},
            {"date": "2024-01-11", "status": "missing"},
            {"date": "2024-01-12", "status": "http_error"},
            {"date": "2024-01-13", "status": "network_error"},
            {"date": "2024-01-14", "status": "empty"},
        ]
        self.assertEqual(
            collected_dates(records), {"2024-01-09", "2024-01-10"}
        )


class MissingDatesTest(unittest.TestCase):
    def test_reports_every_uncollected_date_in_range(self):
        records = [
            {"date": "2024-01-09", "status": "ok"},
            {"date": "2024-01-11", "status": "ok"},
        ]
        gaps = missing_dates(date(2024, 1, 9), date(2024, 1, 13), records)
        self.assertEqual(
            gaps, ["2024-01-10", "2024-01-12", "2024-01-13"]
        )

    def test_inverted_range_is_empty(self):
        self.assertEqual(
            missing_dates(date(2024, 1, 13), date(2024, 1, 9), []), []
        )

    def test_no_manifest_yields_every_date(self):
        gaps = missing_dates(date(2024, 1, 9), date(2024, 1, 11), [])
        self.assertEqual(len(gaps), 3)


class IndexUrlTest(unittest.TestCase):
    def test_month_is_numeric_not_abbreviated(self):
        # The trap that made an early probe 404 on every date: this path segment
        # is DDMMYYYY, unlike the bhavcopy's DDMonYYYY.
        self.assertIn(
            "ind_close_all_01012024.csv", index_url(date(2024, 1, 1))
        )
        self.assertIn(
            "ind_close_all_09122026.csv", index_url(date(2026, 12, 9))
        )

    def test_day_and_month_are_zero_padded(self):
        self.assertIn("ind_close_all_05012024.csv", index_url(date(2024, 1, 5)))
        self.assertIn("ind_close_all_01022024.csv", index_url(date(2024, 2, 1)))


class ClassifyGapsTest(unittest.TestCase):
    """The classifier is what proves the backfill is complete or not."""

    # Satisfies the non-empty guard while asserting no session on any date.
    IDX_EMPTY = [{"date": "1999-01-01", "status": "missing"}]

    def setUp(self):
        self.fo = [
            {"date": "2024-07-01", "status": "ok"},
            {"date": "2024-07-02", "status": "ok"},
        ]
        self.idx = [
            {"date": "2024-07-01", "status": "ok"},
            {"date": "2024-07-02", "status": "ok"},
            # 03-Jul is a real session with a published index but no bhavcopy
            # on disk: a recoverable fetch gap.
            {"date": "2024-07-03", "status": "ok"},
            # 05-Jul is a session that WAS published; its bhavcopy is absent,
            # so it must land in `gap`, not `unpublished`.
            {"date": "2024-07-05", "status": "ok"},
            # 08-Jul is the first session past the archive's end: verified live
            # to return 200 for the index while the bhavcopy 404s.
            {"date": "2024-07-08", "status": "ok"},
            # 04-Jul has no session at all: a holiday.
        ]

    def test_separates_weekend_holiday_gap_and_unpublished(self):
        out = classify_gaps(
            date(2024, 7, 1), date(2024, 7, 8), self.fo, self.idx
        )
        self.assertEqual(out["gap"], ["2024-07-03", "2024-07-05"])
        self.assertEqual(out["holiday"], ["2024-07-04"])
        self.assertEqual(out["weekend"], ["2024-07-06", "2024-07-07"])
        # 08-Jul is the first weekday after the archive ended, with no index
        # entry: unpublished, not a holiday.
        self.assertEqual(out["unpublished"], ["2024-07-08"])

    def test_network_error_is_recoverable_not_permanently_unpublished(self):
        fo = self.fo + [
            {"date": "2024-07-03", "status": "network_error", "error": "timeout"},
            {"date": "2024-07-05", "status": "http_error", "error": "HTTP 503"},
        ]
        out = classify_gaps(date(2024, 7, 1), date(2024, 7, 8), fo, self.idx)
        self.assertEqual(out["gap"], ["2024-07-03", "2024-07-05"])
        self.assertEqual(out["unpublished"], ["2024-07-08"])

    def test_real_404_is_permanently_unpublished(self):
        fo = self.fo + [{"date": "2024-07-03", "status": "missing", "error": "HTTP 404"}]
        out = classify_gaps(date(2024, 7, 1), date(2024, 7, 8), fo, self.idx)
        self.assertEqual(out["unpublished"], ["2024-07-03", "2024-07-08"])

    def test_weekend_sorts_as_weekend_even_with_no_index(self):
        out = classify_gaps(
            date(2024, 7, 6), date(2024, 7, 7), [], self.IDX_EMPTY
        )
        self.assertEqual(out["weekend"], ["2024-07-06", "2024-07-07"])
        self.assertEqual(out["holiday"], [])

    def test_post_cutoff_weekday_with_no_session_is_a_holiday(self):
        # The index, not the cutoff, decides holiday vs. missing. A holiday
        # after 2024-07-05 is still a holiday and must not inflate the
        # count of option data that needs the broker.
        out = classify_gaps(date(2025, 1, 1), date(2025, 1, 3), [], self.IDX_EMPTY)
        self.assertEqual(out["holiday"], ["2025-01-01", "2025-01-02", "2025-01-03"])
        self.assertEqual(out["unpublished"], [])

    def test_never_attempted_session_is_a_recoverable_gap(self):
        idx = [{"date": "2021-03-30", "status": "ok"}]
        out = classify_gaps(
            date(2021, 3, 30), date(2021, 3, 30), [], idx
        )
        self.assertEqual(out["gap"], ["2021-03-30"])

    def test_attempted_404_session_is_unpublished_not_a_gap(self):
        # NSE had a full-day outage on 2021-03-30, so the index close exists
        # but no bhavcopy was ever filed. Once the manifest records that 404,
        # retrying is pointless and it is permanently unavailable.
        fo = [{"date": "2021-03-30", "status": "missing", "error": "HTTP 404"}]
        idx = [{"date": "2021-03-30", "status": "ok"}]
        out = classify_gaps(date(2021, 3, 30), date(2021, 3, 30), fo, idx)
        self.assertEqual(out["unpublished"], ["2021-03-30"])
        self.assertEqual(out["gap"], [])

    def test_missing_index_records_fails_closed(self):
        # With no session oracle every gap would look like a holiday, silently
        # erasing real data loss, so this must refuse instead of guessing.
        with self.assertRaises(ValueError):
            classify_gaps(date(2024, 7, 1), date(2024, 7, 8), self.fo, [])

    def test_index_entry_after_the_cutoff_is_unpublished(self):
        day = FO_ARCHIVE_LAST_DAY + timedelta(days=1)
        out = classify_gaps(day, day, [], [{"date": day.isoformat(), "status": "ok"}])
        self.assertEqual(out["unpublished"], [day.isoformat()])
        self.assertEqual(out["gap"], [])

    def test_index_entry_wins_over_a_weekend(self):
        # 06-Jul-2024 is a Saturday, but NSE sometimes runs a session on a
        # weekend (Muhurat trading), so a published index makes it a session
        # to recover rather than a weekend to ignore.
        self.assertEqual(date(2024, 7, 6).weekday(), 5)
        out = classify_gaps(
            date(2024, 7, 6), date(2024, 7, 6), [], [{"date": "2024-07-06", "status": "ok"}]
        )
        self.assertEqual(out["weekend"], [])
        self.assertEqual(out["unpublished"], ["2024-07-06"])

    def test_collected_dates_are_never_reported(self):
        out = classify_gaps(
            date(2024, 7, 1), date(2024, 7, 2), self.fo, self.idx
        )
        self.assertEqual(
            sum(len(v) for v in out.values()), 0
        )


class TestIndexBackfill(unittest.TestCase):
    def test_fills_only_missing_weekdays_and_records_them(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            dest = pathlib.Path(d) / "index"
            manifest = pathlib.Path(d) / "index_manifest.jsonl"
            nse.append_manifest(manifest, {"date": "2026-12-01", "feed": "index",
                                           "status": "ok", "bytes": 10}, feed="index")
            end = date(2026, 12, 4)
            with patch.object(nse, "fetch_index_day", return_value={
                    "date": "2026-12-03", "feed": "index", "status": "ok", "bytes": 10}) as fetch, \
                 patch.object(nse.time, "sleep"):
                count = nse.backfill_index(dest, manifest, end=end, days=3, delay=0)
            # 12-01 is already collected; 12-02/03/04 are missing weekdays.
            self.assertEqual(count, 3)
            self.assertEqual(fetch.call_count, 3)
            self.assertEqual(fetch.call_args_list[0].args[0], date(2026, 12, 2))
            rows = nse.load_manifest(manifest, feed="index")
            self.assertEqual(len(rows), 4)


class LotSizeTest(unittest.TestCase):
    def test_lot_size_recovered_from_traded_value(self):
        # NSE values the day at the close, so the ratio lands on the lot size.
        rows = [_fut("NIFTY", "25-Jul-2024", 24379.4, 230381, 25)]
        self.assertAlmostEqual(implied_lot_size(rows, "NIFTY"), 25.0, places=6)

    def test_all_expiries_agree_on_the_lot_size(self):
        rows = [
            _fut("NIFTY", "25-Jul-2024", 24379.4, 230381, 25),
            _fut("NIFTY", "29-Aug-2024", 24497.2, 19025, 25),
            _fut("NIFTY", "26-Sep-2024", 24624.5, 3964, 25),
        ]
        self.assertAlmostEqual(implied_lot_size(rows, "NIFTY"), 25.0, places=2)

    def test_option_rows_are_not_used_to_derive_lot_size(self):
        # Option premiums are not index-level, so valuing the day at the close
        # is far looser there; a row with a bad value must not move the answer.
        opt = _fut("NIFTY", "25-Jul-2024", 100.0, 50000, 3)
        opt["INSTRUMENT"] = "NIFTY25JUL202424000CE"
        opt["OPTION_TYP"] = "CE"
        rows = [_fut("NIFTY", "25-Jul-2024", 24379.4, 230381, 25), opt]
        self.assertAlmostEqual(implied_lot_size(rows, "NIFTY"), 25.0, places=6)

    def test_thin_volume_is_ignored(self):
        rows = [_fut("NIFTY", "25-Jul-2024", 24379.4, 10, 3)]
        self.assertIsNone(implied_lot_size(rows, "NIFTY"))

    def test_unknown_symbol_yields_nothing(self):
        rows = [_fut("NIFTY", "25-Jul-2024", 24379.4, 230381, 25)]
        self.assertIsNone(implied_lot_size(rows, "FINNIFTY"))

    def test_timeline_reports_the_real_revision_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            # lot 50 for four sessions, then lot 25 from 2024-04-26
            for day in (date(2024, 4, 23), date(2024, 4, 24), date(2024, 4, 25)):
                _write_fo(dest, day, [_fut("NIFTY", "30-May-2024", 22000, 200000, 50)])
            for day in (date(2024, 4, 26), date(2024, 4, 29), date(2024, 4, 30)):
                _write_fo(dest, day, [_fut("NIFTY", "30-May-2024", 22300, 200000, 25)])
            timeline = lot_size_timeline(dest, ("NIFTY",))
        self.assertEqual(
            timeline,
            [
                {"symbol": "NIFTY", "from": "2024-04-23", "lot": 50},
                {"symbol": "NIFTY", "from": "2024-04-26", "lot": 25},
            ],
        )

    def test_one_bad_day_cannot_fake_a_revision(self):
        # A single file at 30 must not create a regime, or a corrupt download
        # would silently reprice every later option cost.
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            for day, lot in (
                (date(2024, 4, 23), 50),
                (date(2024, 4, 24), 50),
                (date(2024, 4, 25), 30),
                (date(2024, 4, 26), 50),
                (date(2024, 4, 29), 50),
            ):
                _write_fo(dest, day, [_fut("NIFTY", "30-May-2024", 22000, 200000, lot)])
            timeline = lot_size_timeline(dest, ("NIFTY",))
        self.assertEqual(timeline, [{"symbol": "NIFTY", "from": "2024-04-23", "lot": 50}])

    def test_a_lot_size_just_past_the_half_is_not_outvoted(self):
        # Rounding the median would turn one 50.51 day into a fake lot 51; the
        # surrounding days must decide.
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            for day, lot in (
                (date(2024, 4, 23), 50.02),
                (date(2024, 4, 24), 49.98),
                (date(2024, 4, 25), 50.51),
                (date(2024, 4, 26), 50.03),
            ):
                _write_fo(dest, day, [_fut("NIFTY", "30-May-2024", 22000, 200000, lot)])
            timeline = lot_size_timeline(dest, ("NIFTY",))
        self.assertEqual(timeline[0]["lot"], 50)

    def test_lot_size_on_resolves_the_regime_in_force(self):
        timeline = [
            {"symbol": "NIFTY", "from": "2024-01-01", "lot": 50},
            {"symbol": "NIFTY", "from": "2024-04-26", "lot": 25},
        ]
        self.assertEqual(lot_size_on(timeline, "NIFTY", date(2024, 4, 25)), 50)
        self.assertEqual(lot_size_on(timeline, "NIFTY", date(2024, 4, 26)), 25)
        self.assertIsNone(lot_size_on(timeline, "NIFTY", date(2023, 12, 29)))
        self.assertIsNone(lot_size_on(timeline, "BANKNIFTY", date(2024, 5, 1)))


class ExpiryCalendarTest(unittest.TestCase):
    def test_expiries_and_dte_come_from_the_bhavcopy(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            day = date(2024, 7, 5)
            rows = [
                _fut("NIFTY", "25-Jul-2024", 24379, 1000, 25),
                _fut("NIFTY", "29-Aug-2024", 24497, 1000, 25),
            ]
            _write_fo(dest, day, rows)
            out = expiry_calendar(dest, ("NIFTY",))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["date"], "2024-07-05")
        self.assertEqual(out[0]["expiries"], ["2024-07-25", "2024-08-29"])
        self.assertEqual(out[0]["dte"], [20, 55])

    def test_expiries_are_sorted_and_deduplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            day = date(2024, 7, 5)
            rows = [
                _fut("NIFTY", "29-Aug-2024", 24497, 1000, 25),
                _fut("NIFTY", "25-Jul-2024", 24379, 1000, 25),
                _fut("NIFTY", "25-Jul-2024", 24379, 900, 25),
            ]
            _write_fo(dest, day, rows)
            out = expiry_calendar(dest, ("NIFTY",))
        self.assertEqual(out[0]["expiries"], ["2024-07-25", "2024-08-29"])

    def test_malformed_expiry_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            day = date(2024, 7, 5)
            bad = _fut("NIFTY", "not-a-date", 24379, 1000, 25)
            good = _fut("NIFTY", "25-Jul-2024", 24379, 1000, 25)
            _write_fo(dest, day, [bad, good])
            out = expiry_calendar(dest, ("NIFTY",))
        self.assertEqual(out[0]["expiries"], ["2024-07-25"])


class ReadFoRowsTest(unittest.TestCase):
    def test_archive_member_is_found_by_position_not_name(self):
        # NSE has shipped both cased member names; a hard-coded name breaks on
        # whichever variant it stops using.
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            path = _write_fo(dest, date(2024, 7, 5), [_fut("NIFTY", "25-Jul-2024", 24379, 1000, 25)], member="weird_name.csv")
            rows = read_fo_rows(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["SYMBOL"], "NIFTY")

    def test_bom_is_stripped_so_the_header_reads_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            path = _write_fo(dest, date(2024, 7, 5), [_fut("NIFTY", "25-Jul-2024", 24379, 1000, 25)])
            raw = path.read_bytes()
            buf = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(buf, "w") as dst:
                for info in src.infolist():
                    dst.writestr(info.filename, b"\xef\xbb\xbf" + src.read(info.filename))
            path.write_bytes(buf.getvalue())
            rows = read_fo_rows(path)
        self.assertIn("SYMBOL", rows[0])


    def test_calendar_is_chronological_not_glob_order(self):
        # Filenames sort by month name, so April sorts before December. A
        # calendar handed over in glob order is a trap for anything that walks
        # it in order.
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            for day in (date(2021, 12, 1), date(2021, 4, 1), date(2021, 8, 2)):
                _write_fo(dest, day, [_fut("NIFTY", "28-Jan-2022", 17000, 1000, 75)])
            out = expiry_calendar(dest, ("NIFTY",))
        self.assertEqual(
            [r["date"] for r in out], ["2021-04-01", "2021-08-02", "2021-12-01"]
        )


if __name__ == "__main__":
    unittest.main()
