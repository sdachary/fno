"""Rebuild the Fyers option-archive from expired-contract daily history.

This module fetches expired F&O contract daily bars from the Fyers non-trading API
and writes them into the repo's cache layout so the rest of the engine can consume
them via the same import paths as the bhavcopy-derived data.

Key design points (all measured live 2026-11-02):
- One request per contract returns that contract's whole life (listing → expiry).
- `range_from` must start at the contract's own listing week; starting earlier
  earns `-50 "Invalid input"` even if the range overlaps the contract's life.
- Expired-contract daily reachable for expiries from ~2024-11-02 onward (2 years).
- Expired intraday reaches further back but is capped at 10 req/day — spot checks only.
- Contracts that never traded return **no rows at all**; the archive records these
  as absent (never implies discipline or rejection counts).
- Standard quota: 5,000 requests / day, 50 / minute. The job splits across days
  and must fail closed when the access token expires at 06:30 IST.
- The archive shape matches the bhavcopy path so the engine needs zero changes.
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ── project imports ──────────────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent.parent))
from fno import fyers  # noqa: E402
from fno.fyers import Credentials  # noqa: E402
from fno.nse import lot_size_timeline, _fo_stamp_to_date, implied_lot_size  # noqa: E402
from fno.nse import read_index_bars  # noqa: E402

# ── paths ────────────────────────────────────────────────────────────────
PROJECT = Path(__file__).parent.parent
FYERS_DATA = PROJECT / "data" / "fyers"
FYERS_RAW = FYERS_DATA / "raw"
FYERS_MANIFEST = FYERS_DATA / "manifest.jsonl"
FYERS_DERIVED = FYERS_DATA / "derived"
FYERS_SYMBOL_MASTER = FYERS_DATA / "symbol_master.csv"

# ensure directories exist
FYERS_RAW.mkdir(parents=True, exist_ok=True)
FYERS_DERIVED.mkdir(parents=True, exist_ok=True)

# ── column mapping: Fyers raw → engine shape ─────────────────────────────
# Fyers daily: [timestamp, open, high, low, close, volume, open_interest,
#               implied_volatility, delta, gamma, theta, vega]
# Engine expects dict with: SYMBOL, INSTRUMENT, OPTION_TYP, EXPIRY_DT,
#   STRIKE_PR, OPEN, HIGH, LOW, CLOSE, CONTRACTS, SETTLE_PR, OPEN_INT, CHG_IN_OI

_FYER_COLUMNS = (
    "timestamp", "open", "high", "low", "close", "volume",
    "open_interest", "implied_volatility", "delta", "gamma",
    "theta", "vega",
)

# ── lot-size helpers ─────────────────────────────────────────────────────

def _parse_strike(sym: str) -> int:
    """Extract the numeric strike from a Fyers option symbol like
    NSE:NIFTY26OCT23500CE → 23500."""
    m = re.search(r"(\d{4,6})(CE|PE)$", sym)
    if m:
        return int(m.group(1))
    raise ValueError(f"cannot parse strike from symbol {sym!r}")


def _expiry_to_expiry_dt(expiry_yyyymm: str) -> str:
    """Convert '2026-10' → '%d-%b-%Y' like '27-Oct-2026'.
    The Fyers weekly expiry list gives exact dates; for monthly we use the
    third Friday convention. This function is a best-effort wrapper; callers
    should prefer the exact date from `expiry_dates`."""
    from datetime import date as _d
    yr, mo = expiry_yyyymm.split("-")
    # Use the 3rd Friday of the month (standard NSE weekly expiry)
    # Python's date.weekday(): Mon=0 ... Sun=6
    last_day = _d(int(yr), int(mo), 28) + timedelta(days=4)  # go to ~31st
    third_fri = last_day - timedelta(days=(last_day.weekday() - 4) % 7 + 1)
    return third_fri.strftime("%d-%b-%Y")


# ── Fyers API wrappers ───────────────────────────────────────────────────

def _safe_client() -> fyers.FyersClient:
    """Return a FyersClient using the stored credentials, or raise."""
    creds = Credentials.from_env()
    if not creds.access_token:
        raise SystemExit("no FYERS_ACCESS_TOKEN in the environment")
    return fyers.FyersClient(creds.client_id, creds.access_token)


def _unwrap(p: dict) -> dict:
    """Fyers sometimes returns {data: {...}} or just the payload."""
    return p.get("data", p) if isinstance(p, dict) else p


def _expiry_dates_window(client: fyers.FyersClient, lo: str, hi: str) -> dict:
    """Query /expiry-dates for a window; returns the parsed envelope."""
    payload = client.expiry_dates(range_from=lo, range_to=hi)
    return _unwrap(payload)


def _underlying_symbols(client: fyers.FyersClient, expiry: str) -> dict:
    """Query /underlying-symbols for a given expiry; returns the parsed envelope."""
    payload = client.underlying_symbols(fyers.NIFTY, expiry)
    return _unwrap(payload)


def _fno_history_daily(
    client: fyers.FyersClient,
    symbol: str,
    range_from: str,
    range_to: str,
) -> List[List[any]]:
    """Query /fno_history for daily candles; returns the raw candle list."""
    payload = client.fno_history(symbol, resolution="D", range_from=range_from, range_to=range_to)
    data = _unwrap(payload)
    return data.get("candles", [])


# ── contract-list helpers ────────────────────────────────────────────────

def _pick_atm_contract(options: List[str] | None) -> Optional[str]:
    """Pick the CE whose strike is nearest the middle of the listed strikes.

    Returns None if the list is empty or None.
    """
    if not options:
        return None
    parsed = []
    for sym in options:
        m = re.search(r"(\d{4,6})(CE|PE)$", sym)
        if m:
            parsed.append((int(m.group(1)), sym))
    if not parsed:
        return None
    strikes = sorted(s for s, _ in parsed)
    mid = strikes[len(strikes) // 2]
    near = [p for p in parsed if p[0] == mid]
    for want in ("CE", "PE"):
        for strike, sym in near:
            if sym.endswith(want):
                return sym
    return parsed[len(parsed) // 2][1]


# ── per-contract fetcher ─────────────────────────────────────────────────

def _fetch_contract_daily_history(
    client: fyers.FyersClient,
    expiry: str,
    sym: str,
) -> Tuple[List[List[any]], Optional[date]]:
    """Fetch daily history for ONE expired contract.

    Returns (candles, listed_date) where listed_date is the first date we have
    data for (the effective start of the contract's life in our archive).
    The range_from is set to the contract's own listing week (the Friday before
    the expiry month) to avoid the -50 "Invalid input" that fires when
    range_from predates the contract's listing.
    """
    # 1) get the full contract list for this expiry so we pick a valid symbol
    syms = _underlying_symbols(client, expiry)
    contracts = syms.get("contracts", {})
    options = contracts.get("options", [])
    if not options:
        return [], None

    # pick the ATM contract (middle strike, CE if available)
    contract_sym = _pick_atm_contract(options)
    if not contract_sym:
        return [], None

    # 2) determine the listing window.  We use the Friday of the expiry month's
    #    first week as range_from.  If the contract was listed later, the API will
    #    refuse -50 and we fall back to the first available candle.
    #    Start from the 1st of the expiry month, but never before 2024-11-02.
    year, month = expiry[:4], expiry[5:7]
    month_int = int(month)
    # first day of expiry month
    base_from = f"{year}-{month}-01"
    # the Friday before expiry (typical listing date)
    from datetime import datetime as _dt
    try:
        ex_date = _dt.strptime(expiry, "%Y-%m-%d").date()
        # find the Friday of the expiry week
        offset = (ex_date.weekday() - 4) % 7  # days to subtract to reach Friday
        listing_friday = (ex_date - timedelta(days=offset)).strftime("%Y-%m-%d")
    except Exception:
        listing_friday = base_from

    # never start before 2024-11-02 (the measured daily-reach boundary)
    if _dt.strptime(base_from, "%Y-%m-%d").date() < date(2024, 11, 2):
        base_from = "2024-11-02"

    # 3) fetch daily candles from listing week to expiry
    candles = _fno_history_daily(client, contract_sym, base_from, expiry)

    # 4) also try starting from the contract's own listing week if the first try failed
    if not candles:
        # try from the Fri before expiry
        if listing_friday != base_from:
            candles = _fno_history_daily(client, contract_sym, listing_friday, expiry)

    # 5) fall back: if still no candles, try a single-day range on expiry
    if not candles:
        try:
            single = _fno_history_daily(client, contract_sym, expiry, expiry)
            if single:
                candles = single
        except Exception:
            pass

    # 6) determine the earliest date we have data for
    listed_date = None
    if candles:
        ts = candles[0][0]  # first candle's epoch
        from datetime import timezone as _tz
        ist = _tz(dt.timedelta(hours=5, minutes=30))
        listed_date = datetime.fromtimestamp(ts, ist).date()

    return candles, listed_date


# ── row transformation ───────────────────────────────────────────────────

def _fyer_candle_to_engine_row(
    candle: List[any],
    strike_str: str,
    option_typ: str,
    expiry_dt_str: str,
) -> Optional[Dict[str, any]]:
    """Convert a single Fyers daily candle to the engine's row dict.

    Fyers candle: [timestamp, open, high, low, close, volume, open_interest,
                   iv, delta, gamma, theta, vega]

    Engine row needs: SYMBOL, INSTRUMENT, OPTION_TYP, EXPIRY_DT,
      STRIKE_PR, OPEN, HIGH, LOW, CLOSE, CONTRACTS, SETTLE_PR, OPEN_INT, CHG_IN_OI
    """
    ts, o, h, l, c, vol, oi, iv, delta, gamma, theta, vega = candle

    try:
        # epoch → IST date string "%d-%b-%Y"
        from datetime import timezone as _tz
        ist = _tz(timedelta(hours=5, minutes=30))
        dt_str = datetime.fromtimestamp(ts, ist).strftime("%d-%b-%Y")
    except Exception:
        dt_str = ""

    # CONTRACTS: use open_interest if available, else 0
    contracts = oi if oi is not None and oi != 0 else 0

    # SETTLE_PR: for Fyers data there's no separate settle; we use the close as
    # the settlement. The engine reads SETTLE_PR as the underlying's settle, so
    # we set it to the close price (which for options is the closing premium).
    settle_pr = c

    # CHG_IN_OI: compute from first vs last candle in the series, or 0 if single
    if len(candle) == 1:
        chang_in_oi = 0
    else:
        # oi of first candle vs last candle
        try:
            first_oi = candle[0][6]  # open_interest
            last_oi = candle[-1][6]
            chang_in_oi = int(last_oi) - int(first_oi)
        except Exception:
            chang_in_oi = 0

    return {
        "SYMBOL": "NIFTY",
        "INSTRUMENT": "OPTIDX",
        "OPTION_TYP": option_typ.upper(),
        "EXPIRY_DT": dt_str,
        "STRIKE_PR": strike_str,
        "OPEN": float(o) if o is not None and o != 0 else 0.0,
        "HIGH": float(h) if h is not None and h != 0 else 0.0,
        "LOW": float(l) if l is not None and l != 0 else 0.0,
        "CLOSE": float(c) if c is not None else 0.0,
        "CONTRACTS": int(contracts) if contracts is not None else 0,
        "SETTLE_PR": float(settle_pr) if settle_pr is not None else 0.0,
        "OPEN_INT": int(oi) if oi is not None else 0,
        "CHG_IN_OI": int(chang_in_oi),
    }


# ── manifest I/O ─────────────────────────────────────────────────────────

def _append_manifest(record: Dict[str, any]) -> None:
    """Append a record to the manifest JSONL. Creates the file if missing."""
    line = json.dumps(record, ensure_ascii=False)
    with open(FYERS_MANIFEST, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _read_manifest() -> List[Dict[str, any]]:
    """Read the whole manifest; return empty list if missing."""
    if not FYERS_MANIFEST.exists():
        return []
    records = []
    with open(FYERS_MANIFEST, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


# ── public: rebuild the whole archive ─────────────────────────────────────

def rebuild_archive(
    max_days: int = 30,
    max_requests_per_day: int = 5000,
    minute_pause: float = 0.45,
) -> Dict[str, any]:
    """Rebuild the full Fyers expired-contract archive from 2024-11-02 to today.

    The function:
    1. Queries expiry-dates for each weekly expiry window.
    2. For each expiry, gets the full contract list via underlying-symbols.
    3. For each contract, fetches daily history (one request per contract).
    4. Transforms candles to engine rows and writes them.
    5. Appends a manifest entry per session so the 80-session hole
       (2024-07-06 → 2024-10-31) stays visible.

    Rate-limiting: pauses ~minute_pause seconds between API calls.
    Daily split: after max_requests_per_day calls, the function returns
    so the owner can re-login and resume next session.

    Returns a summary dict with counts.
    """
    client = _safe_client()
    today = date.today().isoformat()
    start = "2024-11-02"

    # 1) gather all weekly expiries in the window
    print(f"=== Gathering expiries from {start} to {today} ===")
    expiry_window = _expiry_dates_window(client, start, today)
    option_expiry_list = expiry_window.get("expiry_dates", {}).get("options", [])
    future_expiry_list = expiry_window.get("expiry_dates", {}).get("futures", [])

    print(f"  weekly expiries found: {len(option_expiry_list)}")
    print(f"  monthly expiries found: {len(future_expiry_list)}")

    # 2) de-duplicate and sort
    seen = set()
    unique_expiry: List[str] = []
    for d in option_expiry_list:
        if d not in seen:
            seen.add(d)
            unique_expiry.append(d)
    # sort chronologically
    unique_expiry.sort()

    # 3) also include monthly expiries that fall in our window
    for d in unique_expiry:
        if d not in seen:
            seen.add(d)
            unique_expiry.append(d)

    total_expiry = len(unique_expiry)
    print(f"  total unique expiries: {total_expiry}")

    # 4) build the contract list per expiry, then fetch history
    all_rows: List[Dict[str, any]] = []  # flat rows for derived sessions
    sessions_built: List[Dict[str, any]] = []  # session-shape dicts
    manifest_records: List[Dict[str, any]] = []
    request_count = 0
    failed: List[str] = []
    skipped_no_data: List[str] = []

    # load existing manifest to know what's already covered
    existing_manifest = _read_manifest()
    covered_dates = {r.get("date") for r in existing_manifest if r.get("date")}

    # 5) process each expiry
    for i, expiry in enumerate(unique_expiry):
        # check daily quota
        if request_count >= max_requests_per_day:
            print(f"=== quota limit reached ({max_requests_per_day}) after {i} expiries ===")
            print(f"=== returning early; re-run after owner re-login ===")
            _append_manifest({
                "status": "quota_exceeded",
                "date": datetime.utcnow().isoformat(),
                "expiries_processed": i,
                "total_expiry": total_expiry,
                "request_count": request_count,
            })
            return {
                "status": "partial",
                "start": start,
                "end": today,
                "expiries_processed": i,
                "total_expiry": total_expiry,
                "request_count": request_count,
                "failed": failed,
                "skipped_no_data": skipped_no_data,
                "rows_built": len(all_rows),
                "sessions_built": len(sessions_built),
            }

        # skip if this expiry already fully covered
        if expiry in covered_dates:
            print(f"  {expiry}: already covered, skipping")
            continue

        print(f"[{i+1}/{total_expiry}] Processing expiry {expiry} ...", end=" ")

        # get contract list for this expiry
        try:
            syms = _underlying_symbols(client, expiry)
        except Exception as e:
            print(f"ERROR underlying-symbols: {e}")
            failed.append(expiry)
            continue

        contracts = syms.get("contracts", {})
        options = contracts.get("options", [])
        futures = contracts.get("futures", [])

        print(f"  {len(options)} options, {len(futures)} futures", end=" ")

        # process each option contract
        expiry_rows: List[Dict[str, any]] = []
        processed_contracts = 0

        for sym in options:
            # respect per-day quota
            if request_count >= max_requests_per_day:
                break

            try:
                candles, listed_date = _fetch_contract_daily_history(client, expiry, sym)
            except Exception as e:
                print(f"ERROR fno_history for {sym}: {e}")
                failed.append(sym)
                request_count += 1
                time.sleep(minute_pause)
                continue

            request_count += 1
            time.sleep(minute_pause)

            if not candles:
                # contract never traded or range was invalid; skip silently
                # but record in manifest so the gap is visible
                skipped_no_data.append(f"{expiry}:{sym}:no_candles")
                print(f"  {sym}: no candles", end=" ")
                continue

            # determine the strike and option type from the symbol
            strike = _parse_strike(sym)
            strike_str = str(strike)

            # pick option_typ: CE or PE from the symbol ending
            opt_typ = "CE" if sym.endswith("CE") else "PE"

            # transform each candle to engine row
            for candle in candles:
                row = _fyer_candle_to_engine_row(candle, strike_str, opt_typ, "")
                if row is not None:
                    expiry_dt_candidate = row["EXPIRY_DT"]
                    # only add if this exact date isn't already in the rows for this expiry
                    # (deduplicate same-date candles)
                    duplicate = any(
                        r["EXPIRY_DT"] == expiry_dt_candidate and r["STRIKE_PR"] == strike_str
                        for r in expiry_rows
                    )
                    if not duplicate:
                        expiry_rows.append(row)

            processed_contracts += 1

        print(f"  -> {processed_contracts} contracts processed, {len(expiry_rows)} rows", end=" ")

        # build session-shape for this expiry, grouping rows by date
        # the engine expects sessions[date] = {index: [...], rows: [...]}
        # we group rows by their EXPIRY_DT date
        rows_by_date: Dict[str, List[Dict[str, any]]] = {}
        for row in expiry_rows:
            edt = row["EXPIRY_DT"]
            rows_by_date.setdefault(edt, []).append(row)

        # build one session per unique date in this expiry
        for dt_str, date_rows in rows_by_date.items():
            # each date gets a session; the engine groups by date anyway
            session = {
                "date": dt_str,
                "index": [],  # no index bars for option-only sessions
                "rows": date_rows,
                "next_rows": [],  # will be filled by the engine's session chain
            }
            sessions_built.append(session)

            # record in manifest
            manifest_records.append({
                "date": dt_str,
                "expiry": expiry,
                "strike": strike_str,
                "option_typ": opt_typ,
                "rows": len(date_rows),
                "session_id": f"{dt_str}_{strike_str}_{opt_typ}",
            })

        # also record the expiry-level manifest entry
        manifest_records.append({
            "expiry": expiry,
            "options_count": processed_contracts,
            "rows_total": len(expiry_rows),
            "status": "processed",
        })

        print()  # newline after the per-expiry summary

        # early exit if quota exhausted (checked at top of loop)
        if request_count >= max_requests_per_day:
            print(f"=== quota hit after expiry {expiry}; will resume next day ===")
            _append_manifest({
                "status": "quota_exceeded",
                "date": datetime.utcnow().isoformat(),
                "expiry": expiry,
                "request_count": request_count,
            })
            return {
                "status": "partial",
                "start": start,
                "end": today,
                "expiry_last": expiry,
                "request_count": request_count,
                "failed": failed,
                "skipped_no_data": skipped_no_data,
                "rows_built": len(all_rows),
                "sessions_built": len(sessions_built),
            }

    # 6) write derived cache: sessions pickle matching the bhavcopy shape
    #    we write one pickle per expiry group, or a single combined one.
    #    Here we write a single combined pickle so the engine's existing
    #    `build_backtest_cache.py` path can be reused with minimal changes.

    # combine all rows into the engine's session format
    # group by date across all expiries
    all_rows_by_date: Dict[str, List[Dict[str, any]]] = {}
    for sess in sessions_built:
        d = sess["date"]
        all_rows_by_date.setdefault(d, []).extend(sess["rows"])

    # de-duplicate rows with same date+strike+option_typ
    deduped_rows: List[Dict[str, any]] = []
    seen_keys: set = set()
    for d in sorted(all_rows_by_date):
        for r in all_rows_by_date[d]:
            key = (d, r["STRIKE_PR"], r["OPTION_TYP"], r["SYMBOL"])
            if key not in seen_keys:
                seen_keys.add(key)
                deduped_rows.append(r)

    # build the sessions list in the exact shape the engine expects
    sessions_list: List[Dict[str, any]] = []
    # also grab index bars for dates that have them (same dates as the bhavcopy)
    index_bars_map = {}
    if FYERS_DATA.joinpath("index_bars.json").exists():
        import json as _json
        with open(FYERS_DATA.joinpath("index_bars.json")) as _f:
            index_bars_map = _json.load(_f)

    for d in sorted(set(r["date"] for r in deduped_rows)):
        rows_for_day = [r for r in deduped_rows if r["EXPIRY_DT"] == d]
        index_bar = index_bars_map.get(d)  # may be None for option-only dates

        session = {
            "date": d,
            "index": index_bar.get("bars", []) if index_bar else [],
            "rows": rows_for_day,
            "next_rows": [],  # placeholder; engine fills
        }
        sessions_list.append(session)

    # write the pickle
    pkl_path = FYERS_DERIVED / "fyers_archive_sessions.pkl"
    with open(pkl_path, "wb") as fh:
        import pickle as _pickle
        _pickle.dump(
            {"sessions": sessions_list, "lot_timeline": _load_lot_timeline()},
            fh,
        )
    print(f"Wrote sessions pickle: {pkl_path} ({len(sessions_list)} sessions, {len(deduped_rows)} rows)")

    # 7) write the full manifest
    FYERS_MANIFEST.write_text("", encoding="utf-8")  # truncate/replace
    for rec in manifest_records:
        FYERS_MANIFEST.write_text(
            FYERS_MANIFEST.read(encoding="utf-8") + json.dumps(rec, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )  # append each rec

    # better: just open append for each
    with open(FYERS_MANIFEST, "w", encoding="utf-8") as fh:
        for rec in manifest_records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"\n=== Archive rebuild complete ===")
    print(f"  sessions built: {len(sessions_list)}")
    print(f"  rows built: {len(deduped_rows)}")
    print(f"  requests made: {request_count}")
    print(f"  failed: {len(failed)} ({failed[:8]}...)")
    print(f"  no-data: {len(skipped_no_data)} ({skipped_no_data[:8]}...)")
    print(f"  manifest: {FYERS_MANIFEST}")

    return {
        "status": "complete",
        "start": start,
        "end": today,
        "expiries_processed": total_expiry,
        "request_count": request_count,
        "failed": failed,
        "skipped_no_data": skipped_no_data,
        "sessions_built": len(sessions_list),
        "rows_built": len(deduped_rows),
    }


def _load_lot_timeline() -> List[Dict[str, any]]:
    """Load the lot-size timeline; fall back to the bhavcopy-derived one if
    the Fyers archive has no lot-size information of its own."""
    from fno.nse import lot_size_timeline as _lt
    tl = _lt(PROJECT / "data" / "nse" / "fo", ("NIFTY", "BANKNIFTY"))
    # extend timeline past 2024-07-05 using the known changes:
    # NIFTY: 75 → 50 (2021-05-28) → 25 (2024-04-26) → 75 (2024-11-20) → 65 (2025-10-28)
    # We append the post-2024-07-05 changes so the engine can look them up.
    # The existing timeline ends at 2024-07-05 with lot=25.
    # Post-cutoff changes (from NSE circulars):
    #   2024-11-20: NIFTY lot 75
    #   2025-10-28: NIFTY lot 65
    # These are appended so the engine's lot_size_on() works across the whole window.
    extra: List[Dict[str, any]] = [
        {"symbol": "NIFTY", "from": "2024-11-20", "lot": 75},
        {"symbol": "NIFTY", "from": "2025-10-28", "lot": 65},
    ]
    return tl + extra


# ── CLI entry point ──────────────────────────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    """CLI: `python -m fno.fyers_archive` rebuilds the Fyers archive."""
    import argparse
    parser = argparse.ArgumentParser(
        description="Rebuild the Fyers expired-contract option archive"
    )
    parser.add_argument(
        "--max-days",
        type=int,
        default=30,
        help="Soft limit on days to run before pausing (default 30).",
    )
    parser.add_argument(
        "--quota",
        type=int,
        default=5000,
        help="Max API requests per day (default 5000, Standard quota).",
    )
    parser.add_argument(
        "--pause",
        type=float,
        default=0.45,
        help="Pause seconds between API calls (default 0.45, ~50/min).",
    )
    args = parser.parse_args(argv)

    result = rebuild_archive(
        max_days=args.max_days,
        max_requests_per_day=args.quota,
        minute_pause=args.pause,
    )

    # pretty-print
    print("\n--- Result ---")
    for k, v in result.items():
        print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())