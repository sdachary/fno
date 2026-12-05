"""Tests for FO/index manifest separation (KAN-188)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fno import nse


class TestManifestSeparation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fo = Path(self.tmp.name) / "manifest.jsonl"
        self.idx = Path(self.tmp.name) / "index_manifest.jsonl"

    def test_append_manifest_enforces_feed(self):
        nse.append_manifest(self.fo, {"date": "2024-01-01", "feed": "fo"}, feed="fo")
        with self.assertRaisesRegex(ValueError, "feed mismatch"):
            nse.append_manifest(self.fo, {"date": "2024-01-02", "feed": "index"}, feed="fo")
        self.assertEqual(len(nse.load_manifest(self.fo)), 1)

    def test_load_manifest_filters_by_feed_but_keeps_legacy_rows(self):
        for feed in ("fo", "index", None):
            row = {"date": "2024-01-01"}
            if feed:
                row["feed"] = feed
            nse.append_manifest(self.fo, row)
        self.assertEqual(len(nse.load_manifest(self.fo, feed="fo")), 2)
        self.assertEqual(len(nse.load_manifest(self.fo, feed="index")), 2)
        self.assertEqual(len(nse.load_manifest(self.fo)), 3)

    def test_fetch_wrappers_stamp_their_feed(self):
        from datetime import date
        with patch.object(nse, "fetch_day", return_value={"date": "2024-01-01"}) as call:
            nse.fetch_fo_day(date(2024, 1, 1), Path("x"))
            self.assertEqual(call.call_args.kwargs["feed"], "fo")
            nse.fetch_index_day(date(2024, 1, 1), Path("x"))
            self.assertEqual(call.call_args.kwargs["feed"], "index")

    def test_collected_dates_only_counts_fo_manifest(self):
        nse.append_manifest(self.fo, {"date": "2024-01-01", "feed": "fo", "status": "ok"})
        nse.append_manifest(self.idx, {"date": "2024-01-02", "feed": "index", "status": "ok"})
        self.assertEqual(nse.collected_dates(nse.load_manifest(self.fo, feed="fo")),
                         {"2024-01-01"})
        self.assertEqual(nse.collected_dates(nse.load_manifest(self.idx, feed="index")),
                         {"2024-01-02"})


if __name__ == "__main__":
    unittest.main()
