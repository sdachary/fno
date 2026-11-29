"""DataSource interface for market data.

Backtest and live use the same interface. Implementations:
- NSEMCPDataSource: Cloudflare Worker compatible, zero local deps
- YahooIndexSource: Research-only cross-check, cached, backoff on 429
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any


@dataclass(frozen=True)
class Candle:
    """A single OHLCV candle with timezone-aware timestamp."""
    timestamp: datetime  # UTC, timezone-aware
    open: float
    high: float
    low: float
    close: float
    volume: float
    open_interest: float | None = None
    implied_volatility: float | None = None
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None

    @property
    def date(self) -> date:
        return self.timestamp.date()


@dataclass(frozen=True)
class OptionChainRow:
    """One row from an option chain."""
    symbol: str           # e.g. "NSE:NIFTY24NOV23500CE"
    strike: float
    right: str            # "CE" or "PE"
    expiry: date
    dte: int
    bid: float
    ask: float
    last: float
    volume: int
    open_interest: int
    iv: float | None = None
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None


@dataclass(frozen=True)
class ExpiryInfo:
    """Expiry date information for a symbol."""
    symbol: str
    expiries: list[date]  # All expiries in the window
    weekly: list[date]    # Weekly expiries
    monthly: list[date]   # Monthly expiries


class DataSource(ABC):
    """Abstract interface for market data sources.

    All methods are read-only. Implementations must be thread-safe
    and handle their own caching/rate-limiting.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique identifier for this data source."""
        pass

    @abstractmethod
    async def get_index_candles(
        self,
        symbol: str,          # "NIFTY" or "BANKNIFTY"
        start: date,
        end: date,
        resolution: str = "D"  # "D" daily, "5m" 5-minute
    ) -> list[Candle]:
        """Get index candles for a date range."""
        pass

    @abstractmethod
    async def get_option_chain(
        self,
        underlying: str,      # "NIFTY" or "BANKNIFTY"
        expiry: date | None = None,  # None = nearest
        strike_count: int = 15,      # Strikes per side
    ) -> list[OptionChainRow]:
        """Get live option chain for an underlying."""
        pass

    @abstractmethod
    async def get_expiry_dates(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> ExpiryInfo:
        """Get all expiry dates for a symbol in a window."""
        pass

    @abstractmethod
    async def get_historical_option_data(
        self,
        symbol: str,          # Full option symbol e.g. "NSE:NIFTY24NOV23500CE"
        start: date,
        end: date,
        resolution: str = "D",
    ) -> list[Candle]:
        """Get historical data for an expired contract."""
        pass

    @abstractmethod
    async def health_check(self) -> bool:
        """Check if the data source is reachable."""
        pass


class DataQuality:
    """Data quality checks for candle series."""

    @staticmethod
    def find_gaps(candles: list[Candle], expected_freq: str = "D") -> list[tuple[date, date]]:
        """Find missing dates in a candle series.

        Returns list of (gap_start, gap_end) inclusive.
        """
        if not candles:
            return []

        dates = sorted(c.timestamp.date() for c in candles)
        gaps = []
        for i in range(len(dates) - 1):
            diff = (dates[i + 1] - dates[i]).days
            if diff > 1:
                gaps.append((dates[i] + date.resolution, dates[i + 1] - date.resolution))
        return gaps

    @staticmethod
    def find_duplicates(candles: list[Candle]) -> list[date]:
        """Find dates with duplicate candles."""
        seen = set()
        dupes = set()
        for c in candles:
            d = c.timestamp.date()
            if d in seen:
                dupes.add(d)
            seen.add(d)
        return sorted(dupes)

    @staticmethod
    def validate_ohlc(candles: list[Candle]) -> list[str]:
        """Validate OHLC relationships. Returns list of error messages."""
        errors = []
        for c in candles:
            if c.high < max(c.open, c.close, c.low):
                errors.append(f"{c.date}: high < max(open,close,low)")
            if c.low > min(c.open, c.close, c.high):
                errors.append(f"{c.date}: low > min(open,close,high)")
            if c.volume < 0:
                errors.append(f"{c.date}: negative volume")
        return errors

    @staticmethod
    def validate_option_chain(rows: list[OptionChainRow]) -> list[str]:
        """Validate option chain for anomalies."""
        errors = []
        for r in rows:
            if r.bid > r.ask:
                errors.append(f"{r.symbol}: bid > ask")
            if r.last < r.bid or r.last > r.ask:
                errors.append(f"{r.symbol}: last outside bid/ask")
            if r.volume < 0:
                errors.append(f"{r.symbol}: negative volume")
            if r.open_interest < 0:
                errors.append(f"{r.symbol}: negative OI")
        return errors