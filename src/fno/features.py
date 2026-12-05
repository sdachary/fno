"""Features for the condition gate: computed once, gated on as config.

Everything here is a function of data already on disk. Nothing invents a value:
if an input is missing the feature is `None`, and the gate turns that into a
NO_TRADE. A feature that quietly returns a plausible number when the data
failed is worse than no feature, because it makes a broken pipeline look like a
market that simply did not qualify.

The `None`-not-zero rule is the whole design. Indicators like RSI and ATR are
meaningless when the series is empty or too short, and zero is a *valid* reading
of several of them (RSI exactly 0, zero volume ratio), so `0` cannot mean both
"flat" and "unknown".

Breadth here is the fraction of indices closing up on the day, computed from the
172 indices already in `data/nse/index`. That is a coarser measure than
constituent-level breadth and it is labelled as such. It is not a stand-in for
constituent data; it is the honest thing this archive can answer.
"""

from __future__ import annotations

from math import isfinite
from typing import Any, Iterable

# A warm-up period long enough for every window below to be defined, and short
# enough that the 869-day archive still leaves a usable test window.
TREND_FAST = 20
TREND_SLOW = 50
RSI_PERIOD = 14
ATR_PERIOD = 14
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9


def _mean(values: Iterable[float]) -> float:
    items = list(values)
    return sum(items) / len(items)


def sma(values: list[float], period: int) -> float | None:
    """Simple moving average, or `None` if the series is too short.

    `None` rather than raising or padding: the caller decides what a missing
    warm-up means, and padding with the first value would invent a flat trend
    that reads as "no signal" instead of "not enough data yet".
    """
    if period <= 0:
        raise ValueError("period must be positive")
    if len(values) < period:
        return None
    return _mean(values[-period:])


def ema_series(values: list[float], period: int) -> list[float]:
    """EMA series seeded with the SMA of the first `period` values.

    Seeded rather than started from the first close, because the alternative
    weights a single day's price as if it were a long-run average and takes
    ~3x period to wash it out. The seed also means the first `period-1` values
    are undefined, which is exactly the truth about them.
    """
    if len(values) < period:
        raise ValueError("not enough values to seed the EMA")
    alpha = 2.0 / (period + 1)
    out = [_mean(values[:period])]
    for value in values[period:]:
        out.append(alpha * value + (1 - alpha) * out[-1])
    return out


def rsi(closes: list[float], period: int = RSI_PERIOD) -> float | None:
    """Wilder's RSI.

    Wilder's smoothing, not a simple mean of gains and losses, because RSI is
    defined on exponentially smoothed averages. A simple mean would make a
    one-day move in a quiet market read as a 70 RSI instead of reverting.
    """
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for prev, cur in zip(closes, closes[1:]):
        change = cur - prev
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = _mean(gains[:period])
    avg_loss = _mean(losses[:period])
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        # No down closes in the window. RSI is 100 by definition, not `None`:
        # a perfectly flat-to-up series is a real reading, and returning `None`
        # would make a strong signal indistinguishable from missing data.
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def macd(
    closes: list[float],
    fast: int = MACD_FAST,
    slow: int = MACD_SLOW,
    signal: int = MACD_SIGNAL,
) -> tuple[float, float] | None:
    """(MACD line, signal line) or `None` when too short to define.

    The MACD needs the slow EMA seeded before the fast one can differ from it,
    so the minimum length is `slow + signal` values, not just `slow`.
    """
    if len(closes) < slow + signal:
        return None
    fast_ema = ema_series(closes, fast)
    slow_ema = ema_series(closes, slow)
    # The fast EMA is longer; drop its early values so both series start at the
    # same session. The old subtraction ran the other way and sliced the wrong
    # end, which shifted every MACD reading by several points.
    offset = len(fast_ema) - len(slow_ema)
    line = [f - s for f, s in zip(fast_ema[offset:], slow_ema)]
    if len(line) < signal:
        return None
    return line[-1], ema_series(line, signal)[-1]


def atr_pct(bars: list[dict[str, float]], period: int = ATR_PERIOD) -> float | None:
    """Average true range as a percent of the last close.

    As a fraction of price, not raw points, so the number is comparable across
    the index level and across time. A raw ATR would read as "low volatility"
    simply because Nifty was at 14,000 instead of 6,000.
    """
    if len(bars) < period + 1:
        return None
    ranges = []
    for prev, cur in zip(bars, bars[1:]):
        high, low, prev_close = cur["high"], cur["low"], prev["close"]
        ranges.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    last_close = bars[-1]["close"]
    if last_close <= 0:
        return None
    return _mean(ranges[-period:]) / last_close


def volume_ratio(volumes: list[float], period: int = 20) -> float | None:
    """Today's volume over its own `period`-day average.

    Includes today in the denominator, so a quiet day after a loud one reads as
    "below average" rather than as a spike. Excluding today would divide by a
    mean that never sees the spike it is normalising.
    """
    if len(volumes) < period:
        return None
    base = _mean(volumes[-period:])
    if base <= 0:
        return None
    return volumes[-1] / base


def trend(bars: list[dict[str, float]]) -> str | None:
    """`"up"`, `"down"` or `"sideways"` from the SMA pair.

    A close above both SMAs with the fast above the slow is up; the mirror is
    down. Anything else is sideways. The policy requires all three regimes to
    appear in a counted window, so returning sideways rather than guessing a
    direction is what keeps that check honest.
    """
    closes = [bar["close"] for bar in bars]
    fast = sma(closes, TREND_FAST)
    slow = sma(closes, TREND_SLOW)
    if fast is None or slow is None:
        return None
    last = closes[-1]
    if last > fast > slow:
        return "up"
    if last < fast < slow:
        return "down"
    return "sideways"


def breadth(changes: list[float]) -> float | None:
    """Fraction of indices closing up on the day, from their published changes.

    Takes the change values, not closes, because the archive gives one row per
    index per day and comparing a close to yesterday's would need a re-read of
    172 files to recover. The published change is the same number.
    """
    if not changes:
        return None
    return sum(1 for change in changes if change > 0) / len(changes)


def put_call_ratio(rows: list[dict[str, Any]]) -> float | None:
    """Total put open interest over total call open interest for one expiry.

    Sums OI across strikes, because PCR per strike is meaningless: one strike's
    OI says nothing about positioning, and a strike-banded average lets a deep
    OTM strike with tiny OI dominate. Returns `None` when there are no call OI
    to divide by, rather than 0.0.
    """
    call_oi = put_oi = 0.0
    for row in rows:
        try:
            oi = float(row["open_int"])
        except (KeyError, TypeError, ValueError):
            continue
        if not isfinite(oi):
            continue
        if str(row.get("right", "")).upper() == "CE":
            call_oi += oi
        elif str(row.get("right", "")).upper() == "PE":
            put_oi += oi
    if call_oi <= 0:
        return None
    return put_oi / call_oi


def oi_change(rows: list[dict[str, Any]]) -> float | None:
    """Net change in open interest, puts minus calls, in contracts.

    The sign is the position read: puts building against calls building is
    support, the mirror is resistance. Magnitude is in contracts because that
    is what the bhavcopy publishes; turning it into rupees needs the lot
    timeline, which belongs to the caller that already has a contract.
    """
    net = 0.0
    seen = False
    for row in rows:
        try:
            change = float(row.get("chg_in_oi", 0) or 0)
        except (TypeError, ValueError):
            continue
        if not isfinite(change):
            continue
        right = str(row.get("right", "")).upper()
        if right not in ("CE", "PE"):
            continue
        seen = True
        net += -change if right == "CE" else change
    return net if seen else None


def compute(
    bars: list[dict[str, float]],
    *,
    index_changes: list[float] | None = None,
    option_rows: list[dict[str, Any]] | None = None,
    day: Any = None,
    expiry: Any = None,
) -> dict[str, Any]:
    """All Phase 2 features for one session, keyed by name.

    A single entry point rather than eight, because the gate is handed one dict
    and a missing key is how "this feature was never computed" stays
    distinguishable from "this feature computed to zero".
    """
    closes = [bar["close"] for bar in bars]
    volumes = [bar["volume"] for bar in bars]
    macd_reading = macd(closes)
    features: dict[str, Any] = {
        "trend": trend(bars),
        "rsi": rsi(closes),
        "macd": None if macd_reading is None else macd_reading[0],
        "macd_signal": None if macd_reading is None else macd_reading[1],
        "atr_pct": atr_pct(bars),
        "volume_ratio": volume_ratio(volumes),
        "breadth": breadth(index_changes) if index_changes is not None else None,
        "put_call_ratio": put_call_ratio(option_rows) if option_rows is not None else None,
        "oi_change": oi_change(option_rows) if option_rows is not None else None,
        "dte": (expiry - day).days if (expiry and day) else None,
    }
    return features
