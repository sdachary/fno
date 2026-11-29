"""NSE data via MCP (Model Context Protocol).

Cloudflare Worker compatible — zero local dependencies, no API keys.
Proxies requests to nsearchives.nseindia.com through an MCP server.
"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .base import (
    Candle,
    DataSource,
    OptionChainRow,
    ExpiryInfo,
    DataQuality,
)


BASE = "https://nsearchives.nseindia.com"
FO_PATH = "/content/historical/DERIVATIVES/{year}/{mon}/fo{dd}{mon}{year}bhav.csv.zip"
INDEX_PATH = "/content/indices/ind_close_all_{dd}{mm}{yyyy}.csv"
USER_AGENT = "fno-research/1.0"
FO_ARCHIVE_LAST_DAY = date(2024, 7, 5)

_MONTHS = {
    1: "JAN", 2: "FEB", 3: "MAR", 4: "APR", 5: "MAY", 6: "JUN",
    7: "JUL", 8: "AUG", 9: "SEP", 10: "OCT", 11: "NOV", 12: "DEC",
}
_MONTHS_TITLE = {n: m.title() for n, m in _MONTHS.items()}


class NSEMCPDataSource(DataSource):
    """NSE data source via MCP server.

    The MCP server handles the actual HTTP requests to NSE archives.
    This client sends JSON-RPC requests to the MCP endpoint.
    """

    def __init__(self, mcp_endpoint: str = "http://localhost:3000/mcp"):
        self.mcp_endpoint = mcp_endpoint
        self._cache: dict[str, Any] = {}

    @property
    def name(self) -> str:
        return "nse_mcp"

    async def _mcp_call(self, method: str, params: dict[str, Any]) -> Any:
        """Call MCP server method."""
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        }
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            self.mcp_endpoint,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read().decode())
                if "error" in result:
                    raise RuntimeError(f"MCP error: {result['error']}")
                return result.get("result")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"MCP HTTP {e.code}: {e.read().decode()}")

    def _fo_url(self, day: date) -> str:
        mon = _MONTHS[day.month]
        return BASE + FO_PATH.format(year=day.year, mon=mon, dd=f"{day.day:02d}")

    def _index_url(self, day: date) -> str:
        return BASE + INDEX_PATH.format(
            dd=f"{day.day:02d}", mm=f"{day.month:02d}", yyyy=f"{day.year:04d}"
        )

    async def get_index_candles(
        self,
        symbol: str,
        start: date,
        end: date,
        resolution: str = "D",
    ) -> list[Candle]:
        """Get index candles from NSE index close archive."""
        if resolution != "D":
            raise ValueError("NSE MCP only supports daily resolution")

        cache_key = f"index_{symbol}_{start}_{end}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        # Fetch index data for the range
        params = {"start": start.isoformat(), "end": end.isoformat(), "symbol": symbol}
        result = await self._mcp_call("nse.get_index_candles", params)

        candles = []
        for row in result.get("candles", []):
            candles.append(Candle(
                timestamp=datetime.fromisoformat(row["timestamp"]).replace(tzinfo=timezone.utc),
                open=row["open"],
                high=row["high"],
                low=row["low"],
                close=row["close"],
                volume=row["volume"],
            ))

        self._cache[cache_key] = candles
        return candles

    async def get_option_chain(
        self,
        underlying: str,
        expiry: date | None = None,
        strike_count: int = 15,
    ) -> list[OptionChainRow]:
        """NSE bhavcopy doesn't provide live option chain after 2024-07-05.
        This returns empty list — use Yahoo or other source for live data.
        """
        return []

    async def get_expiry_dates(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> ExpiryInfo:
        """Get expiry dates from bhavcopy archive (historical only)."""
        if end > FO_ARCHIVE_LAST_DAY:
            end = FO_ARCHIVE_LAST_DAY

        params = {"symbol": symbol, "start": start.isoformat(), "end": end.isoformat()}
        result = await self._mcp_call("nse.get_expiry_dates", params)

        weekly = [datetime.fromisoformat(d).date() for d in result.get("weekly", [])]
        monthly = [datetime.fromisoformat(d).date() for d in result.get("monthly", [])]
        all_expiries = sorted(set(weekly + monthly))

        return ExpiryInfo(
            symbol=symbol,
            expiries=all_expiries,
            weekly=weekly,
            monthly=monthly,
        )

    async def get_historical_option_data(
        self,
        symbol: str,
        start: date,
        end: date,
        resolution: str = "D",
    ) -> list[Candle]:
        """Get historical option data from bhavcopy (only to 2024-07-05)."""
        if end > FO_ARCHIVE_LAST_DAY:
            end = FO_ARCHIVE_LAST_DAY

        params = {"symbol": symbol, "start": start.isoformat(), "end": end.isoformat()}
        result = await self._mcp_call("nse.get_historical_option_data", params)

        candles = []
        for row in result.get("candles", []):
            candles.append(Candle(
                timestamp=datetime.fromisoformat(row["timestamp"]).replace(tzinfo=timezone.utc),
                open=row["open"],
                high=row["high"],
                low=row["low"],
                close=row["close"],
                volume=row["volume"],
                open_interest=row.get("open_interest"),
                implied_volatility=row.get("implied_volatility"),
                delta=row.get("delta"),
                gamma=row.get("gamma"),
                theta=row.get("theta"),
                vega=row.get("vega"),
            ))
        return candles

    async def health_check(self) -> bool:
        try:
            result = await self._mcp_call("nse.health_check", {})
            return result.get("status") == "ok"
        except Exception:
            return False


# Fallback: direct HTTP client for environments without MCP
class NSEDirectDataSource(DataSource):
    """Direct HTTP client for NSE archives (fallback when no MCP).

    Used in local development / backtest where MCP server not available.
    """

    def __init__(self):
        self._index_cache: dict[str, list[Candle]] = {}
        self._fo_cache: dict[str, list[Candle]] = {}

    @property
    def name(self) -> str:
        return "nse_direct"

    def _fetch(self, url: str) -> bytes | None:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        except Exception:
            return None

    async def get_index_candles(
        self,
        symbol: str,
        start: date,
        end: date,
        resolution: str = "D",
    ) -> list[Candle]:
        cache_key = f"{symbol}_{start}_{end}"
        if cache_key in self._index_cache:
            return self._index_cache[cache_key]

        import csv
        import io

        candles = []
        current = start
        while current <= end:
            url = self._index_url(current)
            body = self._fetch(url)
            if body:
                text = body.decode("utf-8-sig", errors="replace")
                for row in csv.DictReader(io.StringIO(text)):
                    if row.get("Index Name") != "Nifty 50" and row.get("Index Name") != "Nifty Bank":
                        continue
                    if (symbol == "NIFTY" and row.get("Index Name") != "Nifty 50") or \
                       (symbol == "BANKNIFTY" and row.get("Index Name") != "Nifty Bank"):
                        continue
                    day = datetime.strptime(row["Index Date"], "%d-%m-%Y").date()
                    if start <= day <= end:
                        candles.append(Candle(
                            timestamp=datetime.combine(day, datetime.min.time()).replace(tzinfo=timezone.utc),
                            open=float(row["Open Index Value"]),
                            high=float(row["High Index Value"]),
                            low=float(row["Low Index Value"]),
                            close=float(row["Closing Index Value"]),
                            volume=float(row["Volume"]),
                        ))
            current += timedelta(days=1)
            await asyncio.sleep(0.1)  # Rate limit

        self._index_cache[cache_key] = candles
        return candles

    async def get_option_chain(
        self,
        underlying: str,
        expiry: date | None = None,
        strike_count: int = 15,
    ) -> list[OptionChainRow]:
        # NSE bhavcopy doesn't provide live chain
        return []

    async def get_expiry_dates(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> ExpiryInfo:
        # Would need to parse bhavcopy files
        return ExpiryInfo(symbol=symbol, expiries=[], weekly=[], monthly=[])

    async def get_historical_option_data(
        self,
        symbol: str,
        start: date,
        end: date,
        resolution: str = "D",
    ) -> list[Candle]:
        if end > FO_ARCHIVE_LAST_DAY:
            end = FO_ARCHIVE_LAST_DAY

        import csv
        import io
        import zipfile

        candles = []
        current = start
        while current <= end:
            url = self._fo_url(current)
            body = self._fetch(url)
            if body:
                with zipfile.ZipFile(io.BytesIO(body)) as zf:
                    text = zf.read(zf.namelist()[0]).decode("utf-8-sig", errors="replace")
                    for row in csv.DictReader(io.StringIO(text)):
                        if row.get("SYMBOL") != "NIFTY" and row.get("SYMBOL") != "BANKNIFTY":
                            continue
                        full_sym = f"{row['SYMBOL']}:{row['SYMBOL']}{row['EXPIRY_DT']}{row['STRIKE_PR']}{row['OPTION_TYP']}"
                        if full_sym != symbol:
                            continue
                        try:
                            day = datetime.strptime(row["EXPIRY_DT"], "%d-%b-%Y").date()
                        except Exception:
                            continue
                        candles.append(Candle(
                            timestamp=datetime.combine(day, datetime.min.time()).replace(tzinfo=timezone.utc),
                            open=float(row["OPEN"]),
                            high=float(row["HIGH"]),
                            low=float(row["LOW"]),
                            close=float(row["CLOSE"]),
                            volume=float(row["CONTRACTS"]),
                            open_interest=float(row.get("OPEN_INT", 0)) or None,
                        ))
            current += timedelta(days=1)
            await asyncio.sleep(0.1)

        return candles

    async def health_check(self) -> bool:
        # Check if NSE archive is reachable
        body = self._fetch(self._index_url(date.today()))
        return body is not None


# Factory
def create_nse_source(use_mcp: bool = True, mcp_endpoint: str = "http://localhost:3000/mcp") -> DataSource:
    """Create NSE data source.
    
    Args:
        use_mcp: If True, use MCP server. If False, direct HTTP.
        mcp_endpoint: MCP server endpoint.
    """
    if use_mcp:
        return NSEMCPDataSource(mcp_endpoint)
    return NSEDirectDataSource()