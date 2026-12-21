#!/usr/bin/env python3
"""
Fetch historical NSE F&O bhavcopy from public archive.

Usage:
  python scripts/fetch_nse_archive.py --lookback-days 30 --output-dir data/nse
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fno.datasources.nse_public_archive import NSEPublicArchiveSource

async def main():
    parser = argparse.ArgumentParser(description="Fetch NSE F&O daily archive")
    parser.add_argument("--lookback-days", type=int, default=30)
    parser.add_argument("--output-dir", type=Path, default=Path("data/nse"))
    parser.add_argument("--start-date", type=lambda s: datetime.strptime(s, "%Y-%m-%d").date())
    parser.add_argument("--end-date", type=lambda s: datetime.strptime(s, "%Y-%m-%d").date())
    args = parser.parse_args()

    end_date = args.end_date or datetime.now(timezone.utc).date()
    start_date = args.start_date or (end_date - timedelta(days=args.lookback_days))

    # NSE archive only has data until 2024-07-05
    archive_end = date(2024, 7, 5)
    if start_date > archive_end:
        print(f"Start date {start_date} is after archive end {archive_end}. No data available.")
        return
    if end_date > archive_end:
        print(f"Clamping end date from {end_date} to archive end {archive_end}")
        end_date = archive_end

    source = NSEPublicArchiveSource()
    output_dir = args.output_dir / "archive"
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*50}")
    print(f"Fetching NSE F&O Archive")
    print(f"Range: {start_date} to {end_date}")
    print(f"Output: {output_dir}")
    print(f"{'='*50}")

    current = start_date
    fetched = 0
    failed = 0

    while current <= end_date:
        # Skip weekends (NSE doesn't publish)
        if current.weekday() >= 5:
            current += timedelta(days=1)
            continue

        print(f"  {current}...", end=" ", flush=True)
        
        try:
            record = source.fetch_chain(current)
            
            if record["status"] == "ok" and record["row_count"] > 0:
                # Save raw record
                import json
                output_path = output_dir / f"fo_{current.isoformat()}.json"
                output_path.write_text(json.dumps(record, indent=2))
                print(f"OK ({record['row_count']} rows, {record['nifty_ce_count']} NIFTY CE)")
                fetched += 1
            elif record["status"] == "missing":
                print("MISSING (not published)")
            else:
                print(f"EMPTY ({record['status']})")
                
        except Exception as e:
            print(f"ERROR: {e}")
            failed += 1

        current += timedelta(days=1)

    print(f"\n✅ Complete: {fetched} fetched, {failed} failed")
    print(f"Data saved to: {output_dir}")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())