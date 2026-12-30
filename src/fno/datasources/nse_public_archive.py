"""Public NSE F&O daily archive — read-only daily option-chain source.

The old bhavcopy path (`/content/historical/DERIVATIVES/...`) stops at
2024-07-05. NSE's newer public path in `/content/fo/` still publishes each
session's genuine F&O rows, so this is a public archive, not a licensed feed:
no entitlement, no credentials, and no order path of any kind.

Owner decision 2026-12-17 (KAN-406, Question tool): this archive supplies the
genuine daily NIFTY chain. Daily bars only — no intraday feed. Nothing here
prices a trade: the fetch step persists the raw rows to Oracle and the daily
job reads them back and applies the shared gate, selector and cost code.
"""

from __future__ import annotations

import csv
import hashlib
import io
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, time, timezone
from typing import Any

from .base import Candle, DataSource, ExpiryInfo, OptionChainRow

BASE = "https://nsearchives.nseindia.com"
CHAIN_PATH = "/content/fo/BhavCopy_NSE_FO_0_0_0_{stamp}_F_0000.csv.zip"
INDEX_PATH = "/content/indices/ind_close_all_{ddmmyyyy}.csv"
USER_AGENT = "fno-research/1.0 (public daily F&O archive)"

# UDiFF column -> the legacy bhavcopy key the decision path already reads.
# Translating here keeps backtest and live on one code path: both consume the
# same row dicts whether they came from the old archive or this one.
_COLUMNS = {
    "TckrSymb": "SYMBOL",
    "FinInstrmTp": "INSTRUMENT",
    "OptnTp": "OPTION_TYP",
    "XpryDt": "EXPIRY_DT",
    "StrkPric": "STRIKE_PR",
    "OpnPric": "OPEN",
    "HghPric": "HIGH",
    "LwPric": "LOW",
    "ClsPric": "CLOSE",
    "LastPric": "LAST",
    "TtlTradgVol": "CONTRACTS",
    "OpnIntrst": "OPEN_INT",
    "ChngInOpnIntrst": "CHG_IN_OI",
    "TradDt": "TRAD_DT",
    "NewBrdLotQty": "LOT_SIZE",
}
_INSTRUMENTS = {"IDO": "OPTIDX", "IDF": "FUTIDX", "STO": "OPTSTK", "STF": "FUTSTK"}


def chain_url(day: date) -> str:
    return BASE + CHAIN_PATH.format(stamp=day.strftime("%Y%m%d"))


def index_url(day: date) -> str:
    return BASE + INDEX_PATH.format(ddmmyyyy=day.strftime("%d%m%Y"))


def normalise_rows(text: str) -> list[dict[str, str]]:
    """Map a UDiFF CSV body to the legacy row keys `decide()` reads."""
    rows: list[dict[str, str]] = []
    for raw in csv.DictReader(io.StringIO(text)):
        row = {legacy: (raw.get(source) or "").strip()
               for source, legacy in _COLUMNS.items()}
        instrument = row.get("INSTRUMENT", "").upper()
        row["INSTRUMENT"] = _INSTRUMENTS.get(instrument, instrument)
        if row.get("EXPIRY_DT"):
            try:
                row["EXPIRY_DT"] = date.fromisoformat(row["EXPIRY_DT"]).strftime("%d-%b-%Y")
            except ValueError:
                pass  # an unparseable expiry is dropped by the chain builder
        rows.append(row)
    return rows


class NSEPublicArchiveSource(DataSource):
    """Read-only source for the post-2024-07-05 public F&O daily archive."""

    @property
    def name(self) -> str:
        return "nse_public_archive"

    def _get(self, url: str) -> bytes | None:
        """Fetch bytes; 404 means 'not published', which is data, not an error."""
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise

    def fetch_chain(self, day: date) -> dict[str, Any]:
        """One genuine daily chain for `day`.

        A 404 returns a `missing` record with zero rows. The fetch step must not
        persist that record: an empty fetch on a fresh runner is not a chain.
        """
        url = chain_url(day)
        body = self._get(url)
        if body is None:
            return {
                "date": day.isoformat(), "source": self.name, "url": url,
                "status": "missing", "row_count": 0, "nifty_ce_count": 0,
                "sha256": None, "rows": [],
            }
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            text = archive.read(archive.namelist()[0]).decode("utf-8-sig", errors="replace")
        rows = normalise_rows(text)
        nifty_ce = sum(
            1 for row in rows
            if row.get("SYMBOL") == "NIFTY" and row.get("OPTION_TYP") == "CE"
        )
        return {
            "date": day.isoformat(), "source": self.name, "url": url,
            "status": "ok" if rows else "missing",
            "row_count": len(rows), "nifty_ce_count": nifty_ce,
            "sha256": hashlib.sha256(body).hexdigest(), "rows": rows,
        }

    async def get_index_candles(
        self, symbol: str, start: date, end: date, resolution: str = "D"
    ) -> list[Candle]:
        """Observation-only index candles from the same public archive."""
        wanted = {"NIFTY": "Nifty 50", "BANKNIFTY": "Nifty Bank"}.get(symbol, symbol)
        out: list[Candle] = []
        day = start
        while day <= end:
            body = self._get(index_url(day))
            if body:
                for row in csv.DictReader(io.StringIO(body.decode("utf-8-sig", errors="replace"))):
                    if (row.get("Index Name") or "").strip() != wanted:
                        continue
                    try:
                        stamp = datetime.strptime(row["Index Date"], "%d-%m-%Y").date()
                        out.append(Candle(
                            timestamp=datetime.combine(stamp, time(0, 0), tzinfo=timezone.utc),
                            open=float(row["Open Index Value"]), high=float(row["High Index Value"]),
                            low=float(row["Low Index Value"]), close=float(row["Closing Index Value"]),
                            volume=float(row["Volume"] or 0),
                        ))
                    except (KeyError, TypeError, ValueError):
                        continue
            day = date.fromordinal(day.toordinal() + 1)
        return sorted(out, key=lambda c: c.timestamp)

    async def get_option_chain(
        self, underlying: str, expiry: date | None = None, strike_count: int = 15
    ) -> list[OptionChainRow]:
        """The latest genuine daily chain, for observation."""
        record = self.fetch_chain(datetime.now(timezone.utc).date())
        out: list[OptionChainRow] = []
        for row in record["rows"]:
            if row.get("SYMBOL") != underlying or row.get("OPTION_TYP") not in ("CE", "PE"):
                continue
            try:
                when = datetime.strptime(row["EXPIRY_DT"], "%d-%b-%Y").date()
                if expiry is not None and when != expiry:
                    continue
                out.append(OptionChainRow(
                    symbol=f"NSE:{underlying}{when:%d%b%y}{row['STRIKE_PR']}{row['OPTION_TYP']}",
                    strike=float(row["STRIKE_PR"]), right=row["OPTION_TYP"], expiry=when,
                    dte=(when - datetime.now(timezone.utc).date()).days,
                    bid=float(row["CLOSE"]), ask=float(row["CLOSE"]), last=float(row["LAST"] or 0),
                    volume=int(float(row["CONTRACTS"] or 0)),
                    open_interest=int(float(row["OPEN_INT"] or 0)),
                ))
            except (KeyError, TypeError, ValueError):
                continue
        return sorted(out, key=lambda r: (r.expiry, r.strike, r.right))[:strike_count * 2]

    async def get_expiry_dates(
        self, symbol: str, start: date, end: date
    ) -> ExpiryInfo:
        record = self.fetch_chain(start)
        expiries = sorted({
            datetime.strptime(row["EXPIRY_DT"], "%d-%b-%Y").date()
            for row in record["rows"]
            if row.get("SYMBOL") == symbol and row.get("OPTION_TYP") in ("CE", "PE")
            and start <= datetime.strptime(row["EXPIRY_DT"], "%d-%b-%Y").date() <= end
        })
        return ExpiryInfo(symbol=symbol, expiries=expiries, weekly=[], monthly=[])

    async def get_historical_option_data(
        self, symbol: str, start: date, end: date, resolution: str = "D"
    ) -> list[Candle]:
        """Daily bars for an underlying ticker, read from the archive.

        The archive publishes a ticker (e.g. NIFTY), not a full contract id, so
        `symbol` is the ticker here. This path is observation-only.
        """
        out: list[Candle] = []
        day = start
        while day <= end:
            for row in self.fetch_chain(day)["rows"]:
                if row.get("SYMBOL") != symbol or not row.get("OPEN"):
                    continue
                try:
                    stamp = datetime.strptime(row["TRAD_DT"], "%Y-%m-%d").date()
                    out.append(Candle(
                        timestamp=datetime.combine(stamp, time(0, 0), tzinfo=timezone.utc),
                        open=float(row["OPEN"]), high=float(row["HIGH"]), low=float(row["LOW"]),
                        close=float(row["CLOSE"]), volume=float(row["CONTRACTS"] or 0),
                        open_interest=float(row["OPEN_INT"] or 0),
                    ))
                except (KeyError, TypeError, ValueError):
                    continue
            day = date.fromordinal(day.toordinal() + 1)
        return sorted(out, key=lambda c: c.timestamp)

    async def health_check(self) -> bool:
        return self._get(chain_url(datetime.now(timezone.utc).date())) is not None
