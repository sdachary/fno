import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from fno.nse import (
    FO_ARCHIVE_LAST_DAY,
    append_manifest,
    classify_gaps,
    collected_dates,
    fo_url,
    index_url,
    load_manifest,
    missing_dates,
)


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


if __name__ == "__main__":
    unittest.main()
