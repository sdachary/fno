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
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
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
) -> dict[str, Any]:
    """Download one archive into `target` and return a manifest record.

    Only a stored, non-empty body counts as collected; every other outcome is
    recorded with its status so the gap stays visible.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {
        "date": day.isoformat(),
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
                status = getattr(response, "status", 200)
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
    )

def load_manifest(path: Path) -> list[dict[str, Any]]:
    """Read a JSONL manifest, skipping any truncated final line."""
    records: list[dict[str, Any]] = []
    if not path.exists():
        return records
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def append_manifest(path: Path, record: dict[str, Any]) -> None:
    """Append one record. Append-only so an interrupted run stays resumable."""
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
    attempted = {r["date"] for r in fo_records}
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
                out["gap"].append(key)
        elif day.weekday() >= 5:
            out["weekend"].append(key)
        else:
            out["holiday"].append(key)
    return out




def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download NSE F&O bhavcopy.")
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument(
        "--dest", type=Path, default=Path("data/nse/fo"), help="raw archive directory"
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("data/nse/manifest.jsonl"),
        help="append-only JSONL manifest",
    )
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    parser.add_argument(
        "--kind",
        choices=("fo", "index"),
        default="fo",
        help="fo = option chain bhavcopy; index = index closes (session oracle)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="report gaps without downloading"
    )
    args = parser.parse_args(argv)

    records = load_manifest(args.manifest)

    if args.dry_run:
        gaps = missing_dates(args.start, args.end, records)
        print(f"collected {len(collected_dates(records))} dates")
        print(f"candidate gaps {len(gaps)}: {gaps}")
        return 0

    fetch = fetch_fo_day if args.kind == "fo" else fetch_index_day
    for day in daterange(args.start, args.end):
        record = fetch(day, args.dest)
        append_manifest(args.manifest, record)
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
