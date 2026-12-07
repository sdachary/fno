"""NSE cm-market live data via MCP (stdlib JSON-RPC client).

Observation only: live cash-market/index quotes, 1-3 minutes delayed, for the
status page. No option chain, no greeks, no order book, no credentials. The
provider states the data is for education/research, not real-time trading.
"""

from __future__ import annotations

import json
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
