"""NSE bhavcopy fetcher.

Official, free, no API key. Used as the automatic fallback when the primary
broker API is unavailable, so a broker maintenance window cannot punch a hole in
the paper-trading sample.

Fail-closed by construction: a date is only recorded as collected when a
non-empty body was actually stored. Missing days stay visible in the manifest
instead of being skipped.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, timedelta
from math import isfinite
from pathlib import Path
from typing import Any, Iterator

BASE = "https://nsearchives.nseindia.com"
FO_PATH = "/content/historical/DERIVATIVES/{year}/{mon}/fo{dd}{mon}{year}bhav.csv.zip"
# The index close file is the trading-session oracle: NSE publishes it for every
# trading day, including days with no F&O activity, so it distinguishes a real
# fetch failure from a date that simply had no session.
INDEX_PATH = "/content/indices/ind_close_all_{dd}{mm}{yyyy}.csv"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)
DEFAULT_DELAY = 1.0

# The F&O bhavcopy archive was discontinued after 2024-07-05. Verified live: the
# 05-JUL-2024 file returns 200 and 08-JUL-2024 returns 404, while the index close
# archive still returns 200 for dates through the present. So the option chain is
# free only to 2024-07-05 and anything later needs the broker API.
FO_ARCHIVE_LAST_DAY = date(2024, 7, 5)

# Local destination for the F&O archive. Set by the caller (daily_job.py uses
# ROOT / "data/nse/fo"), but kept here so `fo_chain` can find the files.
FO_DEST = Path("/app/data/nse/fo")

# Contract reference data is derived from the bhavcopy itself rather than from a
# hand-kept list or a separate instrument master, so it stays consistent with the
# very files the backtest reads.
#
# The bhavcopy publishes traded value (VAL_INLAKH, in lakhs) for every contract.
# For a futures row that value is CLOSE * CONTRACTS * market_lot, so the lot size
# is recoverable without any external source. It is a ratio, not an integer, and
# the residual noise comes from NSE valuing the day at the close rather than at
# each trade, so a day lands within ~1.5% of the true integer.
#
# A lot size is a step function with changes announced by circular and in force
# for weeks, so a single day is never treated as a change: a new value has to
# persist before it is believed. Otherwise one bad file would invent a regime
# that silently misprices every option cost downstream.
LOT_SNAP_PCT = 0.02
LOT_REGIME_MIN_DAYS = 3
# Below this, a futures row's volume makes the ratio too noisy to trust.
LOT_MIN_VOLUME = 1000


def fo_url(day: date) -> str:
    """Return the F&O bhavcopy URL for `day`.

    The path segment month is always the three-letter English abbreviation
    regardless of locale, so it is derived from a fixed table rather than
    strftime (which is locale-dependent).
    """
    mon = _MONTHS[day.month]
    return BASE + FO_PATH.format(year=day.year, mon=mon, dd=f"{day.day:02d}")


def index_url(day: date) -> str:
    """Return the index close URL for `day` (numeric DDMMYYYY, no separators)."""
    return BASE + INDEX_PATH.format(
        dd=f"{day.day:02d}", mm=f"{day.month:02d}", yyyy=f"{day.year:04d}"
    )


_MONTHS = {
    1: "JAN",
    2: "FEB",
    3: "MAR",
    4: "APR",
    5: "MAY",
    6: "JUN",
    7: "JUL",
    8: "AUG",
    9: "SEP",
    10: "OCT",
    11: "NOV",
    12: "DEC",
}

# The stored archive names use title-case month ("fo01Apr2021bhav.csv.zip") while
# the URL path month is uppercase. They differ, so both are kept explicit: the
# table avoids relying on the locale-dependent %b the fetcher used to use, and
# matching the existing on-disk casing keeps already-downloaded days cached
# instead of re-fetching 869 files.
_MONTHS_TITLE = {n: m.title() for n, m in _MONTHS.items()}


def read_index_bars(dest: Path) -> list[dict[str, Any]]:
    """The continuous Nifty 50 OHLCV series, de-duplicated across yearly files.

    The files are yearly and each one re-lists the whole index table, so the same
    date can appear in several; the dict keeps the last write per date, which is
    a re-statement of the same numbers rather than a different reading.
    """
    seen: dict[date, dict[str, float]] = {}
    for path in sorted(dest.glob("ind_close_all_*.csv")):
        with path.open(encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                if row.get("Index Name") != "Nifty 50":
                    continue
                day = datetime.strptime(row["Index Date"], "%d-%m-%Y").date()
                seen[day] = {
                    "open": float(row["Open Index Value"]),
                    "high": float(row["High Index Value"]),
                    "low": float(row["Low Index Value"]),
                    "close": float(row["Closing Index Value"]),
                    "volume": float(row["Volume"]),
                }
    return [{"date": day.isoformat(), **bars} for day, bars in sorted(seen.items())]


def read_index_changes(dest: Path, day: date) -> list[float] | None:
    """Published daily change (%) for every index in one session file.

    Breadth needs changes across the index universe, not a single close series.
    Returns None when the file is absent so a missing oracle fails closed.
    """
    path = dest / f"ind_close_all_{day.day:02d}{day.month:02d}{day.year:04d}.csv"
    if not path.exists():
        return None
    changes: list[float] = []
    with path.open(encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            try:
                changes.append(float(row["Change(%)"]))
            except (KeyError, TypeError, ValueError):
                continue
    return changes or None


def read_index_quotes(dest: Path, day: date) -> list[dict[str, Any]]:
    """Published index name and daily change (%) from one session's CSV.

    Used for the sector map: relative strength against Nifty from the same
    NSE-only daily archive, with no new feed and no credentials.
    """
    path = dest / f"ind_close_all_{day.day:02d}{day.month:02d}{day.year:04d}.csv"
    if not path.exists():
        return []
    quotes: list[dict[str, Any]] = []
    with path.open(encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("Index Name") or "").strip()
            try:
                change = float(row["Change(%)"])
            except (KeyError, TypeError, ValueError):
                continue
            if name and isfinite(change):
                quotes.append({"name": name, "change_pct": change})
    return quotes


def daterange(start: date, end: date) -> Iterator[date]:
    """Yield every calendar date from `start` to `end` inclusive."""
    if end < start:
        return
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def fetch_day(
    day: date,
    url: str,
    target: Path,
    *,
    retries: int = 3,
    timeout: int = 60,
    feed: str = "fo",
) -> dict[str, Any]:
    """Download one archive into `target` and return a manifest record.

    Only a stored, non-empty body counts as collected; every other outcome is
    recorded with its status so the gap stays visible.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {
        "date": day.isoformat(),
        "feed": feed,
        "url": url,
        "path": str(target),
        "status": None,
        "bytes": 0,
        "error": None,
    }

    if target.exists() and target.stat().st_size > 0:
        record["status"] = "cached"
        record["bytes"] = target.stat().st_size
        return record

    for attempt in range(1, retries + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as error:
            # 404 means the archive for that day does not exist: a weekend or
            # an exchange holiday. It is not a transient failure.
            record["status"] = "missing" if error.code == 404 else "http_error"
            record["error"] = f"HTTP {error.code}"
            if error.code != 404 and attempt < retries:
                time.sleep(2**attempt)
                continue
            return record
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            record["status"] = "network_error"
            record["error"] = f"{type(error).__name__}: {error}"
            if attempt < retries:
                time.sleep(2**attempt)
                continue
            return record

        if not body:
            record["status"] = "empty"
            record["error"] = "zero-length body"
            if attempt < retries:
                continue
            return record

        target.write_bytes(body)
        record["status"] = "ok"
        record["bytes"] = len(body)
        record["error"] = None
        return record

    return record


def fetch_fo_day(
    day: date, dest: Path, *, retries: int = 3, timeout: int = 60
) -> dict[str, Any]:
    """Download one day of F&O bhavcopy into `dest`."""
    return fetch_day(
        day,
        fo_url(day),
        dest / f"fo{day.day:02d}{_MONTHS_TITLE[day.month]}{day.year}bhav.csv.zip",
        retries=retries,
        timeout=timeout,
        feed="fo",
    )


def fetch_index_day(
    day: date, dest: Path, *, retries: int = 3, timeout: int = 60
) -> dict[str, Any]:
    """Download one day of index closes into `dest`."""
    return fetch_day(
        day,
        index_url(day),
        dest / f"ind_close_all_{day.day:02d}{day.month:02d}{day.year:04d}.csv",
        retries=retries,
        timeout=timeout,
        feed="index",
    )

def backfill_index(
    dest: Path,
    manifest: Path,
    *,
    end: date,
    days: int = 60,
    delay: float = DEFAULT_DELAY,
) -> int:
    """Fetch index closes missing from the last `days` days, newest last.

    The index feed itself is still live (verified 2026-12-04 returns 200 with
    the current parser). A local archive that stops months earlier means runs
    were missed, not that the URL changed. This makes the job heal itself on
    the next run rather than silently reporting UNDECIDED for weeks.
    """
    collected = collected_dates(load_manifest(manifest, feed="index"))
    written = 0
    for offset in range(days, -1, -1):
        day = end - timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        key = day.isoformat()
        if key in collected:
            continue
        target = dest / f"ind_close_all_{day.day:02d}{day.month:02d}{day.year:04d}.csv"
        if target.exists() and target.stat().st_size > 0:
            record = {"date": key, "feed": "index", "url": index_url(day),
                      "path": str(target), "status": "cached", "bytes": target.stat().st_size,
                      "error": None}
        else:
            time.sleep(delay)
            record = fetch_index_day(day, dest)
        append_manifest(manifest, record, feed="index")
        written += 1
    return written


def read_fo_rows(path: Path) -> list[dict[str, str]]:
    """Read one stored bhavcopy zip into row dicts.

    The archive member is read by position rather than by name: NSE has used
    both `fo05JUL2024bhav.csv` and lowercase variants, and a hard-coded member
    name would fail on whichever one it stopped using.
    """
    with zipfile.ZipFile(path) as archive:
        body = archive.read(archive.namelist()[0])
    return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig", errors="replace"))))


def fo_chain(day: date) -> list[dict[str, Any]] | None:
    """Load the F&O bhavcopy for `day` and return the NIFTY call candidates.

    Returns None if the file does not exist (holiday, or feed not published yet).
    """
    # The filename format is fo{DD}{Mon}{YYYY}bhav.csv.zip (e.g., fo08Nov2024bhav.csv.zip)
    fname = f"fo{day.day:02d}{day.strftime('%b').title()}{day.year}bhav.csv.zip"
    path = FO_DEST / fname
    if not path.exists():
        return None
    try:
        rows = read_fo_rows(path)
    except (zipfile.BadZipFile, OSError, IndexError):
        return None
    return nifty_call_candidates(rows, day)


def implied_lot_size(rows: list[dict[str, str]], symbol: str) -> float | None:
    """Recover the market lot size for `symbol` from traded value.

    Uses futures only: their price is an index-level number, so valuing the day
    at the close is accurate and the ratio resolves cleanly to the lot size.
    Option rows are excluded because the same approximation is far looser on a
    single premium.
    """
    samples: list[float] = []
    for row in rows:
        if row.get("SYMBOL") != symbol or "FUT" not in row.get("INSTRUMENT", ""):
            continue
        try:
            close = float(row["CLOSE"])
            volume = float(row["CONTRACTS"])
            value = float(row["VAL_INLAKH"])
        except (KeyError, TypeError, ValueError):
            continue
        if volume < LOT_MIN_VOLUME or close <= 0:
            continue
        samples.append(value * 100000.0 / (close * volume))
    if not samples:
        return None
    return statistics.median(samples)


def _regime_lot(values: list[float]) -> int:
    """Snap a regime's samples to the lot size they agree on.

    The mode of the rounded samples, not the rounded median: a day landing on
    exactly 50.51 must not outvote the surrounding days at 50.
    """
    counts: dict[int, int] = {}
    for value in values:
        counts[round(value)] = counts.get(round(value), 0) + 1
    return max(counts, key=lambda k: (counts[k], -abs(k - statistics.median(values))))


def lot_size_timeline(
    dest: Path, symbols: tuple[str, ...] = ("NIFTY", "BANKNIFTY")
) -> list[dict[str, Any]]:
    """Derive the lot-size change points for each symbol from the local archive.

    Returns one record per regime start: the first date the size was in force
    and the size itself. Days that continue a regime are not emitted.
    """
    by_symbol: dict[str, list[tuple[date, float]]] = {s: [] for s in symbols}
    for path in sorted(dest.glob("fo*bhav.csv.zip")):
        day = _fo_stamp_to_date(path.name)
        if day is None:
            continue
        try:
            rows = read_fo_rows(path)
        except (zipfile.BadZipFile, OSError, IndexError):
            continue
        for symbol in symbols:
            implied = implied_lot_size(rows, symbol)
            if implied is not None:
                by_symbol[symbol].append((day, implied))

    timeline: list[dict[str, Any]] = []
    for symbol in symbols:
        samples = sorted(by_symbol[symbol])
        if not samples:
            continue
        current: list[float] = []
        pending: list[tuple[date, float]] = []
        for day, value in samples:
            if not current:
                current = [value]
                timeline.append(
                    {"symbol": symbol, "from": day.isoformat(), "lot": _regime_lot(current)}
                )
                continue
            if abs(value - statistics.median(current)) <= LOT_SNAP_PCT * statistics.median(current):
                current.append(value)
                pending.clear()
                continue
            pending.append((day, value))
            if len(pending) < LOT_REGIME_MIN_DAYS:
                continue
            current = [v for _, v in pending]
            timeline.append(
                {
                    "symbol": symbol,
                    "from": pending[0][0].isoformat(),
                    "lot": _regime_lot(current),
                }
            )
            pending.clear()
    return sorted(timeline, key=lambda r: (r["symbol"], r["from"]))


def lot_size_on(
    timeline: list[dict[str, Any]], symbol: str, day: date
) -> int | None:
    """Resolve the lot size in force for `symbol` on `day`."""
    hits = [
        r
        for r in timeline
        if r["symbol"] == symbol and date.fromisoformat(r["from"]) <= day
    ]
    return hits[-1]["lot"] if hits else None


def _fo_stamp_to_date(name: str) -> date | None:
    """Parse the `fo05Jul2024bhav` stamp out of a stored filename."""
    stamp = name[2:11]
    for fmt in ("%d%b%Y", "%d%b%y"):
        try:
            return datetime.strptime(stamp, fmt).date()
        except ValueError:
            continue
    return None


def expiry_calendar(
    dest: Path, symbols: tuple[str, ...] = ("NIFTY", "BANKNIFTY")
) -> list[dict[str, Any]]:
    """Build the expiry calendar for each stored session.

    The bhavcopy lists every live contract for the day, so the expiries traded
    that day and their distance are read straight out of it. This is the
    historical calendar only; expiries for sessions after the archive ends are
    not derivable here and belong to the broker feed.
    """
    stamps = []
    for path in sorted(dest.glob("fo*bhav.csv.zip")):
        day = _fo_stamp_to_date(path.name)
        if day is not None:
            stamps.append((day, path))
    out: list[dict[str, Any]] = []
    # Chronological, not glob order: the filenames sort by month name, so
    # "fo01Apr" precedes "fo01Dec" and the calendar would come out scrambled.
    for day, path in sorted(stamps):
        try:
            rows = read_fo_rows(path)
        except (zipfile.BadZipFile, OSError, IndexError):
            continue
        seen: dict[str, set[int]] = {s: set() for s in symbols}
        for row in rows:
            symbol = row.get("SYMBOL")
            if symbol not in seen:
                continue
            try:
                expiry = datetime.strptime(row["EXPIRY_DT"], "%d-%b-%Y").date()
            except (KeyError, TypeError, ValueError):
                continue
            seen[symbol].add(expiry.toordinal())
        for symbol in symbols:
            expiries = sorted(date.fromordinal(o) for o in seen[symbol])
            if not expiries:
                continue
            out.append(
                {
                    "date": day.isoformat(),
                    "symbol": symbol,
                    "expiries": [e.isoformat() for e in expiries],
                    "dte": [(e - day).days for e in expiries],
                }
            )
    return out


def load_manifest(path: Path, *, feed: str | None = None) -> list[dict[str, Any]]:
    """Read a JSONL manifest, skipping any truncated final line.

    `feed` filters records by their source; a legacy record without a feed is
    kept only when no filter is requested, so old manifests stay readable.
    """
    records: list[dict[str, Any]] = []
    if not path.exists():
        return records
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if feed is not None and record.get("feed") not in (None, feed):
            continue
        records.append(record)
    return records


def append_manifest(path: Path, record: dict[str, Any], *, feed: str | None = None) -> None:
    """Append one record. Append-only so an interrupted run stays resumable."""
    if feed is not None and record.get("feed") not in (None, feed):
        raise ValueError(f"manifest feed mismatch: {record.get('feed')} != {feed}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def collected_dates(records: list[dict[str, Any]]) -> set[str]:
    """Return the dates that hold a usable stored body."""
    return {r["date"] for r in records if r.get("status") in {"ok", "cached"}}


def missing_dates(
    start: date, end: date, records: list[dict[str, Any]]
) -> list[str]:
    """Return in-range dates with no collected body, oldest first.

    These are candidates, not failures. `classify_gaps` resolves them.
    """
    have = collected_dates(records)
    return [d.isoformat() for d in daterange(start, end) if d.isoformat() not in have]


def has_session(records: list[dict[str, Any]]) -> set[str]:
    """Return dates the index archive confirms as real trading sessions.

    NSE publishes the index close for every trading day, so a date missing from
    the F&O bhavcopy but present here is a genuine fetch gap, not a holiday.
    """
    return {r["date"] for r in records if r.get("status") in {"ok", "cached"}}


def classify_gaps(
    start: date,
    end: date,
    fo_records: list[dict[str, Any]],
    index_records: list[dict[str, Any]],
) -> dict[str, list[str]]:
    """Sort in-range dates that lack F&O data by why they lack it.

    The F&O bhavcopy is absent for three unrelated reasons, and conflating them
    hides real data loss:

    * ``weekend``  - Saturday or Sunday, and no index close, so no session ran.
    * ``holiday``  - a weekday with no index close either, so no session ran.
    * ``gap``      - a confirmed session that the F&O manifest never records an
      attempt for, so a retry may still recover it.
    * ``unpublished`` - a confirmed session that no free source can supply:
      either dated after NSE stopped publishing, or already attempted and
      answered 404 (NSE had a full-day outage on 2021-03-30, so a session can
      exist with no bhavcopy even before the cutoff).

    The index archive decides holiday vs. missing, never the cutoff. The cutoff
    alone would misfile a pre-cutoff outage as recoverable; the manifest's own
    404 answers are what prove a session is permanently gone.

    Raises ValueError without index records. With no session oracle every
    uncollected date would look like a holiday, which would silently erase
    real data loss, so this fails closed instead.
    """
    if not index_records:
        raise ValueError(
            "classify_gaps needs index records: without the session oracle a "
            "missing bhavcopy cannot be told apart from a holiday"
        )
    fo_have = collected_dates(fo_records)

    def permanent(record: dict[str, Any]) -> bool:
        """Only a real 404 proves a session was never published."""
        return record.get("status") == "missing" or "404" in str(record.get("error") or "")

    attempted = {r["date"] for r in fo_records if permanent(r)}
    idx_have = has_session(index_records)
    out: dict[str, list[str]] = {
        "weekend": [],
        "holiday": [],
        "unpublished": [],
        "gap": [],
    }
    for day in daterange(start, end):
        key = day.isoformat()
        if key in fo_have:
            continue
        # The index archive is checked before the weekday test because NSE runs
        # occasional weekend sessions (Muhurat trading), so a Saturday or Sunday
        # with a published index close is a real trading day, not a weekend.
        if key in idx_have:
            if day > FO_ARCHIVE_LAST_DAY or key in attempted:
                out["unpublished"].append(key)
            else:
                # No attempt, or a timed-out / 5xx / empty attempt after the
                # fetcher's retries: still recoverable, so a later run retries.
                out["gap"].append(key)
        elif day.weekday() >= 5:
            out["weekend"].append(key)
        else:
            out["holiday"].append(key)
    return out




def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download NSE F&O bhavcopy.")
    parser.add_argument("--start", type=date.fromisoformat, help="first day (fetch modes)")
    parser.add_argument("--end", type=date.fromisoformat, help="last day (fetch modes)")
    parser.add_argument(
        "--dest", type=Path, default=Path("data/nse/fo"), help="raw archive directory"
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="append-only JSONL manifest (defaults to the one for --kind)",
    )
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    parser.add_argument(
        "--kind",
        choices=("fo", "index", "lots", "expiries"),
        default="fo",
        help="fo = option chain bhavcopy; index = index closes (session oracle); "
        "lots = derive the market lot size history; expiries = expiry calendar",
    )
    parser.add_argument(
        "--out", type=Path, help="write JSON here instead of stdout (lots, expiries)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="report gaps without downloading"
    )
    args = parser.parse_args(argv)
    manifest = args.manifest or (
        Path("data/nse/index_manifest.jsonl")
        if args.kind == "index"
        else Path("data/nse/manifest.jsonl")
    )

    if args.kind in {"lots", "expiries"}:
        result = (
            lot_size_timeline(args.dest)
            if args.kind == "lots"
            else expiry_calendar(args.dest)
        )
        body = json.dumps(result, indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(body + "\n", encoding="utf-8")
            print(f"wrote {len(result)} rows to {args.out}")
        else:
            print(body)
        return 0

    records = load_manifest(manifest, feed=args.kind)

    # The date check comes before both branches: `--dry-run` reports gaps in a
    # range, so it needs the range as much as a download does.
    if args.start is None or args.end is None:
        parser.error("--start and --end are required, with or without --dry-run")

    if args.dry_run:
        gaps = missing_dates(args.start, args.end, records)
        print(f"collected {len(collected_dates(records))} dates")
        print(f"candidate gaps {len(gaps)}: {gaps}")
        return 0

    fetch = fetch_fo_day if args.kind == "fo" else fetch_index_day
    for day in daterange(args.start, args.end):
        record = fetch(day, args.dest)
        append_manifest(manifest, record, feed=args.kind)
        print(
            f"{record['date']} {record['status']:>13} "
            f"{record['bytes']:>9} {record['error'] or ''}"
        )
        if record["status"] not in {"missing", "cached"}:
            time.sleep(args.delay)

    gaps = missing_dates(args.start, args.end, load_manifest(args.manifest))
    print(f"\ncandidate gaps: {len(gaps)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
