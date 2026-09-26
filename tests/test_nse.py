import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from fno.nse import (
    append_manifest,
    collected_dates,
    fo_url,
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


if __name__ == "__main__":
    unittest.main()
