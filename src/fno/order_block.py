"""Order-block zone: prior session's high/low congestion zone.

An "order block" is a price zone from the prior session's high/low range where
institutional order flow is expected to have left unfilled contracts. Price tends
to respect these zones as either breakout triggers or reversal areas.

This module builds the zone and checks whether current price is inside it.
"""
from __future__ import annotations


def build_order_block_zone(high: float, low: float, test_count_min: int = 2) -> dict[str, float]:
    """Build an order-block zone from a high/low range.

    Returns
    -------
    zone : dict
        mid     : float  - centre of the zone (entry reference)
        width   : float  - total zone width (target proxies)
        confidence : int   - minimum test count threshold (defensive)
    """
    mid = (high + low) / 2.0
    width = high - low
    return {"mid": mid, "width": width, "confidence": test_count_min}


def is_price_in_zone(price: float, zone: dict[str, float]) -> bool:
    """Return True when price is inside the order-block zone boundaries."""
    return zone["mid"] - zone["width"] / 2.0 <= price <= zone["mid"] + zone["width"] / 2.0


def zone_proximity(price: float, zone: dict[str, float]) -> float:
    """Distance from price to the nearest zone boundary, in rupees.

    Negative = inside the zone. Zero = exactly on boundary. Positive = outside.
    """
    lower = zone["mid"] - zone["width"] / 2.0
    upper = zone["mid"] + zone["width"] / 2.0
    if lower <= price <= upper:
        # Inside: return distance to nearest boundary (negative)
        return min(price - lower, upper - price) * -1.0
    # Outside: return positive distance
    if price < lower:
        return lower - price
    return price - upper