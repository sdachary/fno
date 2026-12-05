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
