#!/usr/bin/env python3
"""
Fetch intraday data from Yahoo Finance for NSE/US equity.

Usage:
  python scripts/fetch_yahoo.py --market nse_equity --interval 5m --lookback-days 60 --output-dir data/yahoo
  python scripts/fetch_yahoo.py --market us_equity --interval 5m --lookback-days 60 --output-dir data/yahoo
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fno.datasources.yahoo import YahooIndexSource

MARKET_SYMBOLS = {
    "nse_equity": ["^NSEI", "^NSEBANK"],  # Nifty 50, Bank Nifty
    "us_equity": ["SPY", "QQQ", "IWM", "DIA", "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META"],
}

INTERVAL_MAP = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "60m",
    "1d": "1d",
}

async def fetch_symbol(source: YahooIndexSource, symbol: str, interval: str, 
                       start: date, end: date) -> pd.DataFrame:
    """Fetch data for a single symbol."""
    try:
        candles = await source.get_index_candles(
            symbol=symbol,
            start=start,
            end=end,
            resolution=interval,
        )
        if not candles:
            return pd.DataFrame()
        
        # Convert to DataFrame
        df = pd.DataFrame([{
            "timestamp": c.timestamp,
            "open": c.open,
            "high": c.high,
            "low": c.low,
            "close": c.close,
            "volume": c.volume,
        } for c in candles])
        df = df.set_index("timestamp").sort_index()
        if len(df) > 1 and float(df["volume"].iloc[-1]) == 0.0:
            df = df.iloc[:-1]
        return df
    except Exception as e:
        print(f"Error fetching {symbol}: {e}", file=sys.stderr)
        return pd.DataFrame()


async def main():
    parser = argparse.ArgumentParser(description="Fetch Yahoo Finance intraday data")
    parser.add_argument("--market", choices=["nse_equity", "us_equity", "both"], default="both")
    parser.add_argument("--interval", choices=["1m", "5m", "15m", "30m", "1h", "1d"], default="5m")
    parser.add_argument("--lookback-days", type=int, default=60)
    parser.add_argument("--output-dir", type=Path, default=Path("data/yahoo"))
    parser.add_argument("--symbols", nargs="+", help="Override default symbols")
    args = parser.parse_args()

    markets = ["nse_equity", "us_equity"] if args.market == "both" else [args.market]
    interval = INTERVAL_MAP[args.interval]
    end_date = datetime.now(timezone.utc).date()
    start_date = end_date - timedelta(days=args.lookback_days)

    source = YahooIndexSource()

    for market in markets:
        symbols = args.symbols if args.symbols else MARKET_SYMBOLS[market]
        output_dir = args.output_dir / market
        output_dir.mkdir(parents=True, exist_ok=True)

        print(f"\n{'='*50}")
        print(f"Fetching {market} ({len(symbols)} symbols)")
        print(f"Interval: {args.interval}, Range: {start_date} to {end_date}")
        print(f"{'='*50}")

        for symbol in symbols:
            print(f"  {symbol}...", end=" ", flush=True)
            df = await fetch_symbol(source, symbol, interval, start_date, end_date)
            
            if df.empty:
                print("NO DATA")
                continue

            # Save as parquet
            output_path = output_dir / f"{symbol}.parquet"
            df.to_parquet(output_path, compression="snappy")
            print(f"{len(df)} bars → {output_path}")

    print("\n✅ Yahoo fetch complete")


if __name__ == "__main__":
    asyncio.run(main())