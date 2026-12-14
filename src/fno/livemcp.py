"""NSE cm-market live data via MCP (stdlib JSON-RPC client).

Observation only: live cash-market/index quotes, 1-3 minutes delayed, for the
status page. No option chain, no greeks, no order book, no credentials. The
provider states the data is for education/research, not real-time trading.
"""

from __future__ import annotations

import json
import math
import os
import urllib.request
from typing import Any, Callable

CM_URL = os.environ.get("NSE_CM_MCP_URL", "https://mcp.nseindia.in/cmmkt/mcp")
USER_AGENT = "fno-research/1.0"


def call_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    url: str = CM_URL,
    timeout: int = 30,
) -> dict[str, Any]:
    """Call one MCP tool and decode its JSON text payload; fail closed otherwise."""
    payload = {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    }
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                 "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode()
        if "text/event-stream" in (response.headers.get("Content-Type") or ""):
            lines = [line[5:].strip() for line in raw.splitlines() if line.startswith("data: ")]
            raw = lines[-1] if lines else ""
    envelope = json.loads(raw)
    result = envelope["result"]
    text = result["content"][0]["text"]
    return json.loads(text)


EQUITY_MISSING_FIELDS = (
    "index_constituents",
    "twenty_session_average_turnover",
    "five_minute_stock_candles",
    "bid_ask_quotes",
    "pre_open_volume",
    "relative_volume",
    "verified_catalysts",
    "fo_ban_status",
    "circuit_limits",
    "results_calendar",
    "macro_event_calendar",
    "expiry_calendar",
)


def fetch_equity_lab(client: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """Fetch the official fields that exist and name every blocking field.

    The cm-market MCP has index and VIX quotes, but not the constituent list,
    stock candles, order-book quotes, or the catalyst/ban/circuit/results
    feeds the equity strategy requires. Publishing those available index values
    is useful; inventing the rest would not be.
    """
    call = client or call_tool

    def index_quote(index_name: str) -> dict[str, Any]:
        try:
            payload = call("cm_get_index_quote", {"indexName": index_name})
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    nifty = index_quote("NIFTY 50")
    next50 = index_quote("NIFTY NEXT 50")
    vix = index_quote("INDIA VIX")

    def compact(payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            return {}
        quote = payload.get("index")
        if not isinstance(quote, dict):
            quote = {}
        result: dict[str, Any] = {}
        for source, target in (
            ("last", "last"),
            ("change", "change"),
            ("percChange", "perc_change"),
            ("previousClose", "previous_close"),
        ):
            value = quote.get(source)
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(float(value))
            ):
                result[target] = value
        timestamp = payload.get("nseTimestamp") or quote.get("timeVal")
        if isinstance(timestamp, str) and timestamp.strip():
            result["timestamp"] = timestamp
        return result

    available = {
        name: diagnostics
        for name, diagnostics in (
            ("nifty_50", compact(nifty)),
            ("nifty_next_50", compact(next50)),
            ("india_vix", compact(vix)),
        )
        if diagnostics
    }

    return {
        "state": "unavailable",
        "mode": "paper",
        "live_generation_enabled": False,
        "reason": ["official NSE MCP lacks required intraday equity inputs"],
        "missing_fields": list(EQUITY_MISSING_FIELDS),
        "available": available,
        "signals": [],
        "metrics": {"closed_trades": None, "net_pnl_inr": None, "net_expectancy": None},
    }


def fetch_live(client: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """Snapshot of Nifty, sector indices and market breadth from cm-market."""
    call = client or call_tool
    try:
        nifty = call("cm_get_index_quote", {"indexName": "NIFTY 50"})
        sectors = call("cm_get_live_indices", {"group": "sectoral"})
        wrap = call("cm_get_market_wrap", {})
    except Exception as exc:  # no fabricated live values on a failed feed
        return {"state": "unavailable", "reason": str(exc)}
    return {
        "state": "ok",
        "timestamp": nifty.get("nseTimestamp"),
        "nifty": nifty.get("index", {}),
        "sector_indices": sectors.get("indices", {}).get("sectoral", []),
        "breadth": wrap.get("equityIndices", {}),
        "sectoral": wrap.get("sectoral", {}),
    }
