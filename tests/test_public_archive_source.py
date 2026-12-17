"""Offline tests for the public daily-F&O archive DataSource.

Every HTTP call is patched: no network, no credentials and no fixture prices
reach a decision path from these tests.
"""

import asyncio
import csv
import io
import unittest
import urllib.error
import zipfile
from datetime import date
from unittest.mock import patch

from fno.datasources import nse_public_archive as archive

HEADERS = [
    "TradDt", "BizDt", "Sgmt", "Src", "FinInstrmTp", "FinInstrmId", "ISIN", "TckrSymb",
    "SctySrs", "XpryDt", "FininstrmActlXpryDt", "StrkPric", "OptnTp", "OpnPric", "HghPric",
    "LwPric", "ClsPric", "LastPric", "PrvsClsgPric", "UndrlygPric", "SttlmPric", "OpnIntrst",
    "ChngInOpnIntrst", "TtlTradgVol", "NewBrdLotQty",
]


def _row(**overrides):
    row = {h: "" for h in HEADERS}
    row.update({
        "TradDt": "2026-12-16", "BizDt": "2026-12-16", "FinInstrmTp": "IDO",
        "TckrSymb": "NIFTY", "XpryDt": "2026-12-24", "StrkPric": "25000.00",
        "OptnTp": "CE", "OpnPric": "100", "HghPric": "120", "LwPric": "90",
        "ClsPric": "110", "LastPric": "108", "OpnIntrst": "1000",
        "ChngInOpnIntrst": "50", "TtlTradgVol": "250", "NewBrdLotQty": "75",
    })
    row.update(overrides)
    return row


def _zip(rows):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(rows)
        z.writestr("bhav.csv", out.getvalue())
    return buf.getvalue()


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


class TestPublicArchiveSource(unittest.TestCase):
    def test_url_is_the_new_public_fo_path(self):
        self.assertEqual(
            archive.chain_url(date(2026, 12, 17)),
            "https://nsearchives.nseindia.com/content/fo/"
            "BhavCopy_NSE_FO_0_0_0_20261217_F_0000.csv.zip",
        )

    def test_normalise_maps_udiff_columns_to_legacy_keys(self):
        rows = archive.normalise_rows(self._csv_text([_row()]))
        nifty = [r for r in rows if r["SYMBOL"] == "NIFTY"][0]
        self.assertEqual(nifty["INSTRUMENT"], "OPTIDX")
        self.assertEqual(nifty["OPTION_TYP"], "CE")
        self.assertEqual(nifty["EXPIRY_DT"], "24-Dec-2026")
        self.assertEqual(nifty["STRIKE_PR"], "25000.00")
        self.assertEqual(nifty["CLOSE"], "110")
        self.assertEqual(nifty["CONTRACTS"], "250")
        self.assertEqual(nifty["OPEN_INT"], "1000")
        self.assertEqual(nifty["CHG_IN_OI"], "50")

    @staticmethod
    def _csv_text(rows):
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(rows)
        return out.getvalue()

    def test_fetch_chain_persists_genuine_rows_with_provenance(self):
        body = _zip([_row(), _row(OptnTp="PE", ClsPric="240")])
        with patch.object(archive.urllib.request, "urlopen", return_value=FakeResponse(body)):
            record = archive.NSEPublicArchiveSource().fetch_chain(date(2026, 12, 16))
        self.assertEqual(record["status"], "ok")
        self.assertEqual(record["row_count"], 2)
        self.assertEqual(record["nifty_ce_count"], 1)
        self.assertTrue(record["sha256"])
        self.assertEqual(record["rows"][0]["SYMBOL"], "NIFTY")

    def test_missing_session_returns_no_rows_and_is_not_a_chain(self):
        error = urllib.error.HTTPError("url", 404, "not found", {}, None)
        with patch.object(archive.urllib.request, "urlopen", side_effect=error):
            record = archive.NSEPublicArchiveSource().fetch_chain(date(2026, 12, 17))
        error.close()
        self.assertEqual(record["status"], "missing")
        self.assertEqual(record["rows"], [])

    def test_option_chain_is_observation_only_and_reads_the_same_rows(self):
        body = _zip([_row(), _row(OptnTp="PE", ClsPric="240")])
        with patch.object(archive.urllib.request, "urlopen", return_value=FakeResponse(body)):
            rows = asyncio.run(archive.NSEPublicArchiveSource().get_option_chain("NIFTY"))
        self.assertEqual(len(rows), 2)
        self.assertEqual({r.right for r in rows}, {"CE", "PE"})
        self.assertEqual(rows[0].strike, 25000.0)
        self.assertIsNone(rows[0].delta)  # no invented greeks


if __name__ == "__main__":
    unittest.main()
