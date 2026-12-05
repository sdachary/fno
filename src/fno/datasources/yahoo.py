"""Yahoo Finance index data source — research-only cross-check.

Provides ~60 days of 5-minute bars for ^NSEI (Nifty 50) and ^NSEBANK (Bank Nifty).
Unofficial, may rate-limit cloud IPs — cache heavily, backoff on 429.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .base import Candle, DataSource, DataQuality


YAHOO_BASE = "https://query1.finance.yahoo.com/v8/finance/chart"
SYMBOL_MAP = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
}
USER_AGENT = "fno-research/1.0"
CACHE_TTL = timedelta(hours=1)  # Cache for 1 hour


class YahooIndexSource(DataSource):
    """Yahoo Finance index data for cross-checking.

    Rate limits: ~2000 req/hour per IP on cloud. Cache aggressively.
    """

    def __init__(self):
        self._cache: dict[str, tuple[list[Candle], datetime]] = {}
        self._rate_limit_until: float = 0

    @property
    def name(self) -> str:
        return "yahoo"

    def _yahoo_symbol(self, symbol: str) -> str:
        return SYMBOL_MAP.get(symbol.upper(), symbol)

    def _build_url(self, symbol: str, start: date, end: date, interval: str) -> str:
        ysym = self._yahoo_symbol(symbol)
        period1 = int(datetime.combine(start, datetime.min.time()).replace(tzinfo=timezone.utc).timestamp())
        period2 = int(datetime.combine(end + timedelta(days=1), datetime.min.time()).replace(tzinfo=timezone.utc).timestamp())
        return f"{YAHOO_BASE}/{ysym}?period1={period1}&period2={period2}&interval={interval}&includePrePost=false"

    def _parse_response(self, symbol: str, data: dict[str, Any]) -> list[Candle]:
        result = data.get("chart", {}).get("result", [])
        if not result:
            return []

        chart = result[0]
        timestamps = chart.get("timestamp", [])
        quotes = chart.get("indicators", {}).get("quote", [{}])[0]

        candles = []
        for i, ts in enumerate(timestamps):
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            o = quotes.get("open", [])[i]
            h = quotes.get("high", [])[i]
            l = quotes.get("low", [])[i]
            c = quotes.get("close", [])[i]
            v = quotes.get("volume", [])[i]

            if None in (o, h, l, c, v):
                continue

            candles.append(Candle(
                timestamp=dt,
                open=float(o),
                high=float(h),
                low=float(l),
                close=float(c),
                volume=float(v),
            ))
        return candles

    async def _fetch_with_backoff(self, url: str) -> dict[str, Any] | None:
        """Fetch with exponential backoff on 429."""
        if time.time() < self._rate_limit_until:
            await asyncio.sleep(self._rate_limit_until - time.time() + 1)

        for attempt in range(3):
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    wait = 2 ** attempt * 60  # 1min, 2min, 4min
                    self._rate_limit_until = time.time() + wait
                    await asyncio.sleep(wait)
                    continue
                if e.code == 404:
                    return None
                raise
            except Exception:
                if attempt == 2:
                    raise
                await asyncio.sleep(2 ** attempt)
        return None

    async def get_index_candles(
        self,
        symbol: str,
        start: date,
        end: date,
        resolution: str = "5m",
    ) -> list[Candle]:
        """Get index candles from Yahoo.

        Args:
            symbol: "NIFTY" or "BANKNIFTY"
            start: Start date (inclusive)
            end: End date (inclusive)
            resolution: "5m" (5-minute) or "1d" (daily)

        Returns:
            List of candles, sorted by timestamp.
        """
        if resolution not in ("5m", "1d", "1h"):
            raise ValueError("Yahoo supports 5m, 1h, 1d intervals")

        cache_key = f"{symbol}_{start}_{end}_{resolution}"
        if cache_key in self._cache:
            cached, cached_at = self._cache[cache_key]
            if datetime.now(timezone.utc) - cached_at < CACHE_TTL:
                return cached

        interval = "5m" if resolution == "5m" else ("60m" if resolution == "1h" else "1d")
        url = self._build_url(symbol, start, end, interval)

        data = await self._fetch_with_backoff(url)
        if not data:
            return []

        candles = self._parse_response(symbol, data)
        # Filter to date range (Yahoo may return extra)
        candles = [c for c in candles if start <= c.date <= end]

        self._cache[cache_key] = (candles, datetime.now(timezone.utc))
        return candles

    async def get_option_chain(
        self,
        underlying: str,
        expiry: date | None = None,
        strike_count: int = 15,
    ) -> list:
        # Yahoo doesn't provide option chain
        return []

    async def get_expiry_dates(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> "ExpiryInfo":
        from .base import ExpiryInfo
        return ExpiryInfo(symbol=symbol, expiries=[], weekly=[], monthly=[])

    async def get_historical_option_data(
        self,
        symbol: str,
        start: date,
        end: date,
        resolution: str = "D",
    ) -> list[Candle]:
        # Yahoo doesn't provide option data
        return []

    async def health_check(self) -> bool:
        try:
            url = self._build_url("NIFTY", date.today() - timedelta(days=1), date.today(), "1d")
            data = await self._fetch_with_backoff(url)
            return data is not None
        except Exception:
            return False

    def clear_cache(self) -> None:
        """Clear the response cache."""
        self._cache.clear()

    def get_cache_stats(self) -> dict[str, Any]:
        return {
            "entries": len(self._cache),
            "keys": list(self._cache.keys()),
        }