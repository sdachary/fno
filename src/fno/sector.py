"""Relative strength map from NSE's published index closes (daily only).

Idea donor: heysanjeevv/market-lab (MIT, see third_party/NOTICE.md), rewritten
for the NSE-only daily archive. No broker, no intraday feed, no credentials.
Missing benchmark data is reported, not filled with a plausible number.
"""

from __future__ import annotations

from typing import Any

BENCHMARK = "NIFTY 50"
TOP_N = 5  # presentation limit, not a trading threshold


def relative_strength(
    quotes: list[dict[str, Any]], benchmark: str = BENCHMARK
) -> dict[str, Any]:
    """Rank published indices against the benchmark on one session's change."""
    base = next((q for q in quotes if q.get("name") == benchmark), None)
    if base is None:
        return {"state": "unavailable", "reason": "missing_benchmark", "rows": []}
    try:
        benchmark_change = float(base["change_pct"])
    except (KeyError, TypeError, ValueError):
        return {"state": "unavailable", "reason": "missing_benchmark", "rows": []}

    rows = []
    for quote in quotes:
        name = quote.get("name")
        if not name or name == benchmark:
            continue
        try:
            change = float(quote["change_pct"])
        except (KeyError, TypeError, ValueError):
            continue
        rows.append({
            "name": name,
            "change_pct": change,
            "vs_benchmark_pct": change - benchmark_change,
        })
    rows.sort(key=lambda r: r["vs_benchmark_pct"], reverse=True)
    if not rows:
        return {"state": "unavailable", "reason": "no_index_rows", "rows": []}
    return {
        "state": "ok",
        "benchmark": benchmark,
        "benchmark_change_pct": benchmark_change,
        "leaders": rows[:TOP_N],
        "laggards": rows[-TOP_N:][::-1],
        "rows": rows,
    }
