"""Fail-closed cash-equity intraday paper engine (KAN-371).

This module is deliberately separate from the option champion. It decides one
non-options paper session from explicit inputs, applies the owner's risk rules,
and prices the result after configurable charges. It has no broker, order, or
execution dependency.

The important invariant is that unknown is not zero. A missing quote, boolean,
catalyst, candle, or threshold makes that check unavailable and the session
cannot trade. The official NSE MCP does not currently supply every required
input, so production publishing stays unavailable rather than synthesising a
paper trade.
"""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field
from decimal import Decimal
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import ledger, trading
from .datasources.base import Candle

DEFAULT_PATH = Path("config/equity_intraday.toml")

_REQUIRED_NUMERIC = (
    "capital.paper_capital_inr",
    "capital.risk_per_trade_inr",
    "capital.target_notional_inr",
    "capital.notional_tolerance_pct",
    "capital.max_position_notional_multiple",
    "universe.min_average_turnover_inr",
    "universe.average_turnover_lookback_sessions",
    "universe.expected_constituents_per_index",
    "universe.max_bid_ask_spread_pct",
    "universe.min_atr_5m_pct",
    "universe.max_atr_5m_pct",
    "universe.min_gap_pct",
    "universe.max_gap_pct",
    "selection.retain_count",
    "selection.max_trades_per_day",
    "indicators.atr_period",
    "indicators.ema_fast_period",
    "indicators.ema_slow_period",
    "indicators.opening_range_minutes",
    "indicators.breakout_volume_lookback",
    "indicators.breakout_volume_multiple",
    "indicators.signal_max_age_minutes",
    "exit.stop_cap_pct",
    "exit.atr_stop_multiple",
    "exit.half_at_r",
    "exit.target_r",
    "exit.target_search_max_pct",
    "exit.trail_ema_period",
    "risk.min_net_reward_risk",
    "risk.stop_after_losses",
    "risk.daily_loss_stop_inr",
    "risk.daily_profit_stop_inr",
    "risk.weekly_loss_stop_inr",
    "risk.same_side_reentry_minutes",
    "market_stay_out.vix_max",
    "market_stay_out.vix_jump_pct",
    "market_stay_out.nifty_opening_range_min_pct",
    "market_stay_out.max_vwap_crossings",
    "market_stay_out.max_absolute_gap_pct",
    "paper.min_calendar_days",
    "paper.min_closed_trades",
    "charges.brokerage_per_order_inr",
    "charges.stt_sell_pct",
    "charges.exchange_pct",
    "charges.sebi_pct",
    "charges.stamp_buy_pct",
    "charges.gst_pct",
    "charges.slippage_bps",
)

_REQUIRED_BOOLS = (
    "mode.live_generation_enabled",
    "setup_a.enabled",
    "setup_b.enabled",
    "market_stay_out.require_nifty_direction_agreement",
)

_REQUIRED_CLOCKS = (
    "session.market_open",
    "session.latest_entry_time",
    "session.flat_by",
    "setup_b.latest_entry_time",
)


@dataclass(frozen=True)
class EquityCandidate:
    """One morning candidate and every field needed to judge it."""

    symbol: str
    index: str
    average_turnover_inr: float | None = None
    average_turnover_sessions: int | None = None
    bid: float | None = None
    ask: float | None = None
    gap_pct: float | None = None
    catalyst: str | None = None
    catalyst_known: bool | None = None
    fo_banned: bool | None = None
    near_circuit: bool | None = None
    results_today: bool | None = None
    result_is_catalyst: bool | None = None
    pre_open_volume: float | None = None
    relative_volume: float | None = None
    available_inventory: int | None = None
    quote_at: datetime | None = None
    candles: tuple[Candle, ...] = ()


@dataclass(frozen=True)
class MarketContext:
    """Market-wide context for one intraday session."""

    at: datetime
    nifty_previous_close: float | None = None
    nifty_candles: tuple[Candle, ...] = ()
    vix: float | None = None
    previous_vix: float | None = None
    macro_event: bool | None = None
    monthly_expiry: bool | None = None
    universe_complete: bool | None = None
    universe_date: date | None = None
    universe_members: tuple[tuple[str, str], ...] = ()


@dataclass
class RiskState:
    """Mutable counters kept outside the pure signal calculation.

    ``trades_today`` and ``consecutive_losses`` are session-scoped: create or
    reset them at the start of each paper session while carrying the weekly
    P&L forward. Fills and closes are explicit transitions, so an open symbol
    cannot be filled twice and a win resets the consecutive-loss streak.
    """

    session_date: date | None = None
    week_start: date | None = None
    trades_today: int = 0
    consecutive_losses: int = 0
    daily_pnl_inr: float = 0.0
    weekly_pnl_inr: float = 0.0
    open_symbols: set[str] = field(default_factory=set)
    last_exits: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def for_session(
        cls, session_date: date, weekly_pnl_inr: float = 0.0
    ) -> "RiskState":
        """Create a scoped state snapshot for one paper session."""
        if not isinstance(session_date, date):
            raise ValueError("session_date must be a date")
        if not _finite(weekly_pnl_inr):
            raise ValueError("weekly_pnl_inr must be finite")
        return cls(
            session_date=session_date,
            week_start=session_date - timedelta(days=session_date.weekday()),
            weekly_pnl_inr=float(weekly_pnl_inr),
        )

    def record_fill(self, *, symbol: str, side: str, at: datetime) -> None:
        """Record one paper fill and reserve the symbol for the session."""
        if not symbol.strip():
            raise ValueError("symbol must not be empty")
        if side not in ("long", "short"):
            raise ValueError("side must be long or short")
        if at.tzinfo is None:
            raise ValueError("fill time must be timezone-aware")
        if symbol in self.open_symbols:
            raise ValueError("symbol already has an open paper position")
        self.trades_today += 1
        self.open_symbols.add(symbol)

    def record_closed_trade(
        self,
        *,
        symbol: str,
        side: str,
        at: datetime,
        net_pnl_inr: float,
    ) -> None:
        """Close one recorded fill and reset losses after a non-loss."""
        if not symbol.strip():
            raise ValueError("symbol must not be empty")
        if side not in ("long", "short"):
            raise ValueError("side must be long or short")
        if at.tzinfo is None:
            raise ValueError("closed trade time must be timezone-aware")
        if not _finite(net_pnl_inr):
            raise ValueError("net_pnl_inr must be finite")
        if symbol not in self.open_symbols:
            raise ValueError("symbol has no open paper position")
        self.consecutive_losses = 0 if float(net_pnl_inr) >= 0 else self.consecutive_losses + 1
        self.daily_pnl_inr += float(net_pnl_inr)
        self.weekly_pnl_inr += float(net_pnl_inr)
        self.open_symbols.discard(symbol)
        self.last_exits[symbol] = {"side": side, "at": at.isoformat()}


def load_config(path: str | Path = DEFAULT_PATH) -> dict[str, Any]:
    """Load and validate the paper strategy config; missing values fail closed."""
    with open(path, "rb") as handle:
        config = tomllib.load(handle)
    if config.get("mode", {}).get("status") != "paper":
        raise ValueError("equity_intraday mode must be paper")
    if config.get("mode", {}).get("live_generation_enabled") is not False:
        raise ValueError("equity_intraday live generation must remain disabled")
    for key in _REQUIRED_NUMERIC:
        value = trading.require(config, key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"unconfigured: {key}")
        if not math.isfinite(float(value)):
            raise ValueError(f"unconfigured: {key}")
    for key in _REQUIRED_CLOCKS:
        _clock(config, key)
    for key in _REQUIRED_BOOLS:
        if not isinstance(trading.require(config, key), bool):
            raise ValueError(f"unconfigured: {key}")
    timezone = trading.require(config, "session.timezone")
    if not isinstance(timezone, str) or not timezone.strip():
        raise ValueError("unconfigured: session.timezone")
    try:
        ZoneInfo(timezone)
    except Exception as exc:
        raise ValueError("unconfigured: session.timezone") from exc
    indices = trading.require(config, "universe.indices")
    if (
        not isinstance(indices, list)
        or len(indices) != 2
        or any(not isinstance(index, str) or not index.strip() for index in indices)
        or set(indices) != {"NIFTY 50", "NIFTY NEXT 50"}
    ):
        raise ValueError("unconfigured: universe.indices")
    sides = trading.require(config, "mode.allowed_sides")
    if not isinstance(sides, list) or not sides or any(side not in ("long", "short") for side in sides):
        raise ValueError("mode.allowed_sides must contain long or short")
    if "short" in sides and config["mode"].get("short_inventory_supported") is not True:
        raise ValueError("short inventory support must be explicit")
    _validate_ranges(config)
    return config


def _validate_ranges(config: dict[str, Any]) -> None:
    positive = (
        "capital.paper_capital_inr",
        "capital.risk_per_trade_inr",
        "capital.target_notional_inr",
        "capital.max_position_notional_multiple",
        "universe.min_average_turnover_inr",
        "universe.expected_constituents_per_index",
        "universe.max_bid_ask_spread_pct",
        "universe.min_atr_5m_pct",
        "universe.max_atr_5m_pct",
        "universe.max_gap_pct",
        "indicators.breakout_volume_multiple",
        "exit.stop_cap_pct",
        "exit.atr_stop_multiple",
        "exit.half_at_r",
        "exit.target_r",
        "exit.target_search_max_pct",
        "risk.daily_loss_stop_inr",
        "risk.daily_profit_stop_inr",
        "risk.weekly_loss_stop_inr",
        "paper.min_calendar_days",
        "paper.min_closed_trades",
    )
    for key in positive:
        if _number(config, key) <= 0:
            raise ValueError(f"invalid range: {key}")
    nonnegative = (
        "capital.notional_tolerance_pct",
        "universe.min_gap_pct",
        "risk.same_side_reentry_minutes",
        "market_stay_out.vix_max",
        "market_stay_out.vix_jump_pct",
        "market_stay_out.nifty_opening_range_min_pct",
        "market_stay_out.max_absolute_gap_pct",
        "charges.brokerage_per_order_inr",
        "charges.stt_sell_pct",
        "charges.exchange_pct",
        "charges.sebi_pct",
        "charges.stamp_buy_pct",
        "charges.gst_pct",
        "charges.slippage_bps",
    )
    for key in nonnegative:
        if _number(config, key) < 0:
            raise ValueError(f"invalid range: {key}")
    for key in (
        "universe.average_turnover_lookback_sessions",
        "universe.expected_constituents_per_index",
        "selection.retain_count",
        "selection.max_trades_per_day",
        "indicators.atr_period",
        "indicators.ema_fast_period",
        "indicators.ema_slow_period",
        "indicators.breakout_volume_lookback",
        "indicators.signal_max_age_minutes",
        "exit.trail_ema_period",
        "risk.stop_after_losses",
        "paper.min_closed_trades",
    ):
        _integer(config, key)
    if _number(config, "capital.notional_tolerance_pct") >= 100:
        raise ValueError("invalid range: capital.notional_tolerance_pct")
    if _number(config, "universe.min_atr_5m_pct") > _number(config, "universe.max_atr_5m_pct"):
        raise ValueError("invalid range: ATR bounds")
    if _number(config, "universe.min_gap_pct") > _number(config, "universe.max_gap_pct"):
        raise ValueError("invalid range: gap bounds")
    if _number(config, "risk.min_net_reward_risk") < 1:
        raise ValueError("invalid range: risk.min_net_reward_risk")
    if _number(config, "exit.half_at_r") >= _number(config, "exit.target_r"):
        raise ValueError("invalid range: exit R multiples")
    if _number(config, "indicators.opening_range_minutes") % 5:
        raise ValueError("invalid range: indicators.opening_range_minutes")
    if _clock(config, "session.market_open") >= _clock(config, "setup_b.latest_entry_time"):
        raise ValueError("invalid range: session market open")
    if _clock(config, "setup_b.latest_entry_time") > _clock(config, "session.latest_entry_time"):
        raise ValueError("invalid range: setup B cutoff")
    if _clock(config, "session.flat_by") <= _clock(config, "session.latest_entry_time"):
        raise ValueError("invalid range: session.flat_by")


def _number(config: dict[str, Any], key: str) -> float:
    value = trading.require(config, key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"unconfigured: {key}")
    return float(value)


def _integer(config: dict[str, Any], key: str) -> int:
    value = _number(config, key)
    if value < 1 or not value.is_integer():
        raise ValueError(f"unconfigured: {key}")
    return int(value)


def _clock(config: dict[str, Any], key: str) -> time:
    value = trading.require(config, key)
    try:
        return time.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(f"unconfigured: {key}") from exc


def _rates(config: dict[str, Any]) -> dict[str, float]:
    return {
        key: _number(config, f"charges.{key}")
        for key in (
            "brokerage_per_order_inr",
            "stt_sell_pct",
            "exchange_pct",
            "sebi_pct",
            "stamp_buy_pct",
            "gst_pct",
        )
    }


def _finite(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


def _positive(value: Any) -> bool:
    return _finite(value) and float(value) > 0


def _aware_datetime(value: Any) -> datetime | None:
    """Parse an ISO timestamp only when it carries an explicit timezone."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _local_candles(
    candles: tuple[Candle, ...] | list[Candle],
    timezone: ZoneInfo,
    market_open: time,
    as_of: datetime | None = None,
) -> tuple[list[Candle], list[str]]:
    """Validate a complete, ordered 5-minute session."""
    missing: list[str] = []
    if not candles:
        return [], ["five_minute_candles"]
    ordered = sorted(candles, key=lambda candle: candle.timestamp)
    if as_of is not None:
        # Candle timestamps are interval starts. A bar is complete only after
        # its five-minute interval closes, so including timestamp <= as_of
        # would leak the unfinished bar into the decision.
        ordered = [
            candle for candle in ordered
            if candle.timestamp + timedelta(minutes=5) <= as_of
        ]
    if len({candle.timestamp for candle in ordered}) != len(ordered):
        missing.append("duplicate_candles")
    for candle in ordered:
        if candle.timestamp.tzinfo is None:
            missing.append("timezone_aware_candles")
            break
        if not all(_finite(value) for value in (
            candle.open, candle.high, candle.low, candle.close, candle.volume
        )):
            missing.append("invalid_candle")
            break
        if (
            candle.volume < 0
            or min(candle.open, candle.high, candle.low, candle.close) <= 0
            or candle.low > min(candle.open, candle.close)
            or candle.high < max(candle.open, candle.close)
        ):
            missing.append("invalid_candle")
            break
    if missing:
        return [], missing
    local = [
        Candle(
            timestamp=candle.timestamp.astimezone(timezone),
            open=float(candle.open),
            high=float(candle.high),
            low=float(candle.low),
            close=float(candle.close),
            volume=float(candle.volume),
        )
        for candle in ordered
    ]
    if local[0].timestamp.time().replace(tzinfo=None) != market_open:
        missing.append("opening_candle")
    for previous, current in zip(local, local[1:]):
        if current.timestamp - previous.timestamp != timedelta(minutes=5):
            missing.append("incomplete_5m_candles")
            break
    return local, missing


def _ema(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    result = sum(values[:period]) / period
    alpha = 2.0 / (period + 1.0)
    for value in values[period:]:
        result = alpha * value + (1.0 - alpha) * result
    return result


def _vwap(candles: list[Candle]) -> float | None:
    volume = sum(candle.volume for candle in candles)
    if volume <= 0:
        return None
    return sum(
        ((candle.high + candle.low + candle.close) / 3.0) * candle.volume
        for candle in candles
    ) / volume


def _atr(candles: list[Candle], period: int) -> float | None:
    if len(candles) < period + 1:
        return None
    ranges: list[float] = []
    for previous, current in zip(candles, candles[1:]):
        ranges.append(max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        ))
    value = sum(ranges[:period]) / period
    for current in ranges[period:]:
        value = ((period - 1) * value + current) / period
    return value


def _vwap_crossings(candles: list[Candle]) -> int | None:
    signs: list[int] = []
    cumulative_value = 0.0
    cumulative_volume = 0.0
    for candle in candles:
        typical = (candle.high + candle.low + candle.close) / 3.0
        cumulative_value += typical * candle.volume
        cumulative_volume += candle.volume
        if cumulative_volume <= 0:
            return None
        signs.append(1 if candle.close >= cumulative_value / cumulative_volume else -1)
    return sum(left != right for left, right in zip(signs, signs[1:]))


def _opening_range(candles: list[Candle], minutes: int) -> list[Candle] | None:
    expected = minutes // 5
    if expected < 1 or len(candles) < expected:
        return None
    first = candles[0].timestamp
    return [
        candle for candle in candles
        if first <= candle.timestamp < first + timedelta(minutes=minutes)
    ]


def _universe_mapping(
    market: MarketContext,
    config: dict[str, Any],
    session_date: date,
) -> tuple[dict[str, str] | None, list[str]]:
    """Resolve dated index membership from the supplied constituent snapshot."""
    if market.universe_complete is not True:
        return None, ["universe_members"]
    if market.universe_date != session_date:
        return None, ["universe_date"]
    indices = trading.require(config, "universe.indices")
    expected = _integer(config, "universe.expected_constituents_per_index")
    mapping: dict[str, str] = {}
    counts = {index: 0 for index in indices}
    for member in market.universe_members:
        if not isinstance(member, (tuple, list)) or len(member) != 2:
            return None, ["universe_members"]
        index, symbol = member
        if (
            not isinstance(index, str)
            or not isinstance(symbol, str)
            or index not in counts
            or not symbol.strip()
            or symbol in mapping
        ):
            return None, ["universe_members"]
        mapping[symbol] = index
        counts[index] += 1
    if any(count != expected for count in counts.values()):
        return None, ["universe_members"]
    return mapping, []


def _market_reading(
    market: MarketContext, config: dict[str, Any]
) -> dict[str, Any]:
    timezone = ZoneInfo(trading.require(config, "session.timezone"))
    market_open = _clock(config, "session.market_open")
    if market.at.tzinfo is None:
        return {
            "candles": [],
            "vwap": None,
            "opening_range_pct": None,
            "direction": None,
            "vwap_crossings": None,
            "missing": ["as_of_timezone"],
            "blocked": [],
        }
    session_date = market.at.astimezone(timezone).date()
    candles, missing = _local_candles(
        market.nifty_candles, timezone, market_open, market.at
    )
    if candles and candles[0].timestamp.date() != session_date:
        missing.append("market_session_date")
    latest_close = candles[-1].timestamp + timedelta(minutes=5) if candles else None
    if latest_close and market.at - latest_close > timedelta(
        minutes=_number(config, "indicators.signal_max_age_minutes")
    ):
        missing.append("stale_market_candles")
    if not _positive(market.nifty_previous_close):
        missing.append("nifty_previous_close")
    if not _finite(market.vix) or float(market.vix) < 0:
        missing.append("india_vix")
    if not _finite(market.previous_vix) or float(market.previous_vix) <= 0:
        missing.append("previous_india_vix")
    if market.macro_event is None:
        missing.append("macro_event_calendar")
    if market.monthly_expiry is None:
        missing.append("expiry_calendar")
    universe_mapping, universe_missing = _universe_mapping(
        market, config, session_date
    )
    missing.extend(universe_missing)
    opening = _opening_range(candles, _integer(config, "indicators.opening_range_minutes"))
    vwap = _vwap(candles)
    if opening is None:
        missing.append("nifty_opening_range")
    if vwap is None:
        missing.append("nifty_vwap")
    missing = sorted(set(missing))
    reading: dict[str, Any] = {
        "as_of": market.at,
        "candles": candles,
        "vwap": vwap,
        "opening_range_pct": None,
        "direction": None,
        "vwap_crossings": None,
        "universe_by_symbol": universe_mapping,
        "missing": missing,
        "blocked": [],
    }
    if missing:
        return reading
    latest = candles[-1].close
    previous = float(market.nifty_previous_close)
    reading["direction"] = 1 if latest > previous else -1 if latest < previous else 0
    reading["opening_range_pct"] = (
        max(candle.high for candle in opening) - min(candle.low for candle in opening)
    ) / previous * 100.0
    reading["vwap_crossings"] = _vwap_crossings(candles)
    if reading["vwap_crossings"] is None:
        reading["missing"].append("nifty_vwap_crossings")
        return reading
    blocked: list[str] = []
    if market.macro_event:
        blocked.append("macro_event")
    if market.monthly_expiry:
        blocked.append("monthly_expiry")
    if float(market.vix) > _number(config, "market_stay_out.vix_max"):
        blocked.append("vix_above_limit")
    vix_jump = (float(market.vix) - float(market.previous_vix)) / float(market.previous_vix) * 100.0
    if vix_jump > _number(config, "market_stay_out.vix_jump_pct"):
        blocked.append("vix_jump")
    if reading["opening_range_pct"] < _number(config, "market_stay_out.nifty_opening_range_min_pct"):
        blocked.append("nifty_opening_range_too_narrow")
    if reading["vwap_crossings"] > _integer(config, "market_stay_out.max_vwap_crossings"):
        blocked.append("excessive_nifty_vwap_crossings")
    reading["blocked"] = blocked
    return reading


def _candidate_reading(
    candidate: EquityCandidate,
    config: dict[str, Any],
    as_of: datetime | None = None,
) -> dict[str, Any]:
    timezone = ZoneInfo(trading.require(config, "session.timezone"))
    market_open = _clock(config, "session.market_open")
    quote_at = candidate.quote_at
    missing: list[str] = []
    if quote_at is None:
        missing.append("quote_timestamp")
    elif quote_at.tzinfo is None:
        missing.append("quote_timestamp_timezone")
    elif as_of is not None and quote_at > as_of:
        missing.append("quote_timestamp_future")
    elif as_of is not None and as_of - quote_at > timedelta(
        minutes=_number(config, "indicators.signal_max_age_minutes")
    ):
        missing.append("stale_quote")
    effective_as_of = (
        quote_at
        if isinstance(quote_at, datetime) and quote_at.tzinfo is not None
        else as_of
    )
    candles, candle_missing = _local_candles(
        candidate.candles, timezone, market_open, effective_as_of
    )
    missing.extend(candle_missing)
    quote_date = (
        effective_as_of.astimezone(timezone).date()
        if isinstance(effective_as_of, datetime)
        and effective_as_of.tzinfo is not None
        else None
    )
    if candles and quote_date is not None and candles[0].timestamp.date() != quote_date:
        missing.append("candidate_session_date")
    latest_close = candles[-1].timestamp + timedelta(minutes=5) if candles else None
    if latest_close and effective_as_of is not None and effective_as_of - latest_close > timedelta(
        minutes=_number(config, "indicators.signal_max_age_minutes")
    ):
        missing.append("stale_candidate_candles")
    atr = _atr(candles, _integer(config, "indicators.atr_period"))
    vwap = _vwap(candles)
    ema_fast = _ema([candle.close for candle in candles], _integer(config, "indicators.ema_fast_period"))
    ema_slow = _ema([candle.close for candle in candles], _integer(config, "indicators.ema_slow_period"))
    if atr is None:
        missing.append("atr_5m")
    if vwap is None:
        missing.append("vwap")
    if ema_fast is None:
        missing.append("ema9")
    if ema_slow is None:
        missing.append("ema21")
    if not _positive(candidate.average_turnover_inr):
        missing.append("average_turnover")
    if (
        not isinstance(candidate.average_turnover_sessions, int)
        or isinstance(candidate.average_turnover_sessions, bool)
        or candidate.average_turnover_sessions != _integer(
            config, "universe.average_turnover_lookback_sessions"
        )
    ):
        missing.append("average_turnover_sessions")
    if not _positive(candidate.bid) or not _positive(candidate.ask) or float(candidate.ask) < float(candidate.bid):
        missing.append("bid_ask")
    if not _finite(candidate.gap_pct):
        missing.append("gap")
    if candidate.catalyst_known is None:
        missing.append("catalyst_status")
    if candidate.fo_banned is None:
        missing.append("fo_ban_status")
    if candidate.near_circuit is None:
        missing.append("circuit_status")
    if candidate.results_today is None:
        missing.append("results_calendar")
    if candidate.result_is_catalyst is None:
        missing.append("result_catalyst_status")
    if not _finite(candidate.pre_open_volume) or float(candidate.pre_open_volume) < 0:
        missing.append("pre_open_volume")
    if not _positive(candidate.relative_volume):
        missing.append("relative_volume")
    if (
        _finite(candidate.gap_pct)
        and float(candidate.gap_pct) < 0
        and "short" in trading.require(config, "mode.allowed_sides")
        and (
            not isinstance(candidate.available_inventory, int)
            or isinstance(candidate.available_inventory, bool)
            or candidate.available_inventory < 0
        )
    ):
        missing.append("available_inventory")
    missing = sorted(set(missing))
    reading: dict[str, Any] = {
        "candles": candles,
        "atr": atr,
        "atr_pct": None if atr is None or not candles else atr / candles[-1].close * 100.0,
        "vwap": vwap,
        "ema_fast": ema_fast,
        "ema_slow": ema_slow,
        "spread_pct": None,
        "missing": missing,
        "blocked": [],
    }
    if missing:
        return reading
    midpoint = (float(candidate.bid) + float(candidate.ask)) / 2.0
    reading["spread_pct"] = (float(candidate.ask) - float(candidate.bid)) / midpoint * 100.0
    blocked: list[str] = []
    if candidate.index not in trading.require(config, "universe.indices"):
        blocked.append("outside_universe")
    if float(candidate.average_turnover_inr) < _number(config, "universe.min_average_turnover_inr"):
        blocked.append("average_turnover_too_low")
    if reading["spread_pct"] >= _number(config, "universe.max_bid_ask_spread_pct"):
        blocked.append("bid_ask_spread_too_wide")
    if reading["atr_pct"] < _number(config, "universe.min_atr_5m_pct"):
        blocked.append("atr_too_low")
    if reading["atr_pct"] > _number(config, "universe.max_atr_5m_pct"):
        blocked.append("atr_too_high")
    absolute_gap = abs(float(candidate.gap_pct))
    if absolute_gap < _number(config, "universe.min_gap_pct"):
        blocked.append("gap_too_small")
    if absolute_gap > _number(config, "universe.max_gap_pct"):
        blocked.append("gap_too_large")
    if absolute_gap > _number(config, "market_stay_out.max_absolute_gap_pct"):
        blocked.append("gap_over_hard_limit")
    if candidate.catalyst_known is not True or not (candidate.catalyst or "").strip():
        blocked.append("catalyst_not_known")
    if candidate.fo_banned:
        blocked.append("fo_banned")
    if candidate.near_circuit:
        blocked.append("near_circuit")
    if candidate.results_today and candidate.result_is_catalyst is not True:
        blocked.append("same_day_results")
    reading["blocked"] = blocked
    return reading


def _nifty_aligned(
    market_reading: dict[str, Any], at: datetime, side: str, timezone: ZoneInfo
) -> bool | None:
    candles = [
        candle for candle in market_reading["candles"]
        if candle.timestamp + timedelta(minutes=5) <= at
    ]
    if not candles:
        return None
    vwap = _vwap(candles)
    if vwap is None:
        return None
    close = candles[-1].close
    if side == "long":
        return close > vwap
    return close < vwap


def _aligned(side: str, close: float, vwap: float, fast: float, slow: float) -> bool:
    """Price, VWAP, EMA9 and EMA21 all point in the same direction."""
    if side == "long":
        return close > vwap > fast > slow
    return close < vwap < fast < slow


def _signal(
    candidate: EquityCandidate,
    candidate_reading: dict[str, Any],
    market_reading: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any] | None:
    candles = candidate_reading["candles"]
    timezone = ZoneInfo(trading.require(config, "session.timezone"))
    decision_at = candidate.quote_at
    if (
        not isinstance(decision_at, datetime)
        or decision_at.tzinfo is None
        or decision_at > market_reading["as_of"]
    ):
        return None
    decision_local = decision_at.astimezone(timezone)
    opening = _opening_range(candles, _integer(config, "indicators.opening_range_minutes"))
    if opening is None:
        return None
    range_high = max(candle.high for candle in opening)
    range_low = min(candle.low for candle in opening)
    gap = float(candidate.gap_pct)
    side = "long" if gap > 0 else "short" if gap < 0 else None
    if side is None or side not in trading.require(config, "mode.allowed_sides"):
        return None
    latest_entry = _clock(config, "session.latest_entry_time")
    fast_period = _integer(config, "indicators.ema_fast_period")
    slow_period = _integer(config, "indicators.ema_slow_period")
    volume_lookback = _integer(config, "indicators.breakout_volume_lookback")
    max_signal_age = _number(config, "indicators.signal_max_age_minutes")

    if config.get("setup_a", {}).get("enabled") is True:
        if decision_local.time().replace(tzinfo=None) > latest_entry:
            return None
        for index in range(len(opening), len(candles)):
            candle = candles[index]
            candle_close = candle.timestamp + timedelta(minutes=5)
            if candle_close.time().replace(tzinfo=None) > latest_entry:
                break
            if (decision_at - candle_close).total_seconds() > max_signal_age * 60:
                continue
            broke = candle.close > range_high if side == "long" else candle.close < range_low
            if not broke:
                continue
            prefix = candles[: index + 1]
            vwap = _vwap(prefix)
            fast = _ema([item.close for item in prefix], fast_period)
            slow = _ema([item.close for item in prefix], slow_period)
            atr = _atr(prefix, _integer(config, "indicators.atr_period"))
            if vwap is None or fast is None or slow is None or atr is None:
                continue
            if not _aligned(side, candle.close, vwap, fast, slow):
                continue
            prior = candles[max(0, index - volume_lookback): index]
            if len(prior) < volume_lookback:
                continue
            average_volume = sum(item.volume for item in prior) / len(prior)
            if average_volume <= 0 or candle.volume < _number(config, "indicators.breakout_volume_multiple") * average_volume:
                continue
            if _nifty_aligned(market_reading, candle_close, side, timezone) is not True:
                continue
            structural = candle.low if side == "long" else candle.high
            return {
                "setup": "A",
                "side": side,
                "at": decision_at.isoformat(),
                "signal_at": candle_close.isoformat(),
                "entry_price": candle.close,
                "atr": atr,
                "vwap": vwap,
                "ema_fast": fast,
                "ema_slow": slow,
                "volume_ratio": candle.volume / average_volume,
                "structural_stop": structural,
                "opening_range_high": range_high,
                "opening_range_low": range_low,
            }

    if config.get("setup_b", {}).get("enabled") is True:
        setup_b_cutoff = _clock(config, "setup_b.latest_entry_time")
        if decision_local.time().replace(tzinfo=None) >= setup_b_cutoff:
            return None
        for index in range(len(opening), len(candles)):
            candle = candles[index]
            candle_close = candle.timestamp + timedelta(minutes=5)
            if candle_close.time().replace(tzinfo=None) >= setup_b_cutoff:
                break
            if (decision_at - candle_close).total_seconds() > max_signal_age * 60:
                continue
            prefix = candles[: index + 1]
            vwap = _vwap(prefix)
            fast = _ema([item.close for item in prefix], fast_period)
            slow = _ema([item.close for item in prefix], slow_period)
            atr = _atr(prefix, _integer(config, "indicators.atr_period"))
            if vwap is None or fast is None or slow is None or atr is None:
                continue
            if side == "long":
                rejected = (
                    candle.low <= vwap
                    and candle.low <= slow
                    and candle.close > candle.open
                    and candle.close > vwap
                    and candle.close > slow
                )
                structural = candle.low
            else:
                rejected = (
                    candle.high >= vwap
                    and candle.high >= slow
                    and candle.close < candle.open
                    and candle.close < vwap
                    and candle.close < slow
                )
                structural = candle.high
            if not rejected:
                continue
            if _nifty_aligned(market_reading, candle_close, side, timezone) is not True:
                continue
            return {
                "setup": "B",
                "side": side,
                "at": decision_at.isoformat(),
                "signal_at": candle_close.isoformat(),
                "entry_price": candle.close,
                "atr": atr,
                "vwap": vwap,
                "ema_fast": fast,
                "ema_slow": slow,
                "volume_ratio": None,
                "structural_stop": structural,
                "opening_range_high": range_high,
                "opening_range_low": range_low,
            }
    return None


def _risk_state_missing(state: RiskState) -> list[str]:
    """Name invalid risk counters instead of treating them as zero."""
    missing: list[str] = []
    if not isinstance(state.session_date, date):
        missing.append("risk_session_date")
    if not isinstance(state.week_start, date):
        missing.append("risk_week_start")
    if (
        not isinstance(state.trades_today, int)
        or isinstance(state.trades_today, bool)
        or state.trades_today < 0
    ):
        missing.append("trades_today")
    if (
        not isinstance(state.consecutive_losses, int)
        or isinstance(state.consecutive_losses, bool)
        or state.consecutive_losses < 0
    ):
        missing.append("consecutive_losses")
    if not _finite(state.daily_pnl_inr):
        missing.append("daily_pnl_inr")
    if not _finite(state.weekly_pnl_inr):
        missing.append("weekly_pnl_inr")
    if not isinstance(state.open_symbols, set) or any(
        not isinstance(symbol, str) or not symbol.strip()
        for symbol in state.open_symbols
    ):
        missing.append("open_symbols")
    if not isinstance(state.last_exits, dict):
        missing.append("last_exits")
    else:
        for symbol, exit_state in state.last_exits.items():
            if (
                not isinstance(symbol, str)
                or not symbol.strip()
                or not isinstance(exit_state, dict)
                or exit_state.get("side") not in ("long", "short")
                or _aware_datetime(exit_state.get("at")) is None
            ):
                missing.append("last_exits")
                break
    return missing


def _risk_reasons(
    state: RiskState,
    candidate: EquityCandidate,
    side: str,
    at: datetime,
    config: dict[str, Any],
) -> list[str]:
    reasons: list[str] = []
    if state.trades_today >= _integer(config, "selection.max_trades_per_day"):
        reasons.append("max_trades_per_day")
    if state.consecutive_losses >= _integer(config, "risk.stop_after_losses"):
        reasons.append("stop_after_two_losses")
    if state.daily_pnl_inr <= -_number(config, "risk.daily_loss_stop_inr"):
        reasons.append("daily_loss_stop")
    if state.daily_pnl_inr >= _number(config, "risk.daily_profit_stop_inr"):
        reasons.append("daily_profit_ceiling")
    if state.weekly_pnl_inr <= -_number(config, "risk.weekly_loss_stop_inr"):
        reasons.append("weekly_loss_stop")
    if candidate.symbol in state.open_symbols:
        reasons.append("no_averaging_down")
    last = state.last_exits.get(candidate.symbol)
    if last and last.get("side") == side:
        last_at = _aware_datetime(last.get("at"))
        if last_at is None or at < last_at:
            reasons.append("same_side_reentry_status_unavailable")
        else:
            minutes = (at - last_at).total_seconds() / 60.0
            if minutes < _number(config, "risk.same_side_reentry_minutes"):
                reasons.append("same_side_reentry_cooldown")
    return reasons


def _fill_at_stop(price: float, side: str, slippage_bps: float) -> float:
    slip = slippage_bps / 10_000.0
    return price * (1.0 - slip) if side == "long" else price * (1.0 + slip)


def _fill_at_exit(price: float, side: str, slippage_bps: float) -> float:
    slip = slippage_bps / 10_000.0
    return price * (1.0 - slip) if side == "long" else price * (1.0 + slip)


def _max_loss(plan: dict[str, Any], quantity: int, rates: dict[str, float]) -> float:
    stop_fill = _fill_at_stop(plan["stop"], plan["side"], plan["slippage_bps"])
    charges = ledger.equity_round_trip_charges(
        plan["entry_fill"], stop_fill, quantity, rates, side=plan["side"]
    )
    return abs(plan["entry_fill"] - stop_fill) * quantity + charges["total"]


def _net_reward(
    plan: dict[str, Any], quantity: int, target: float, rates: dict[str, float]
) -> float:
    """Net reward from the declared half-at-1.5R plus remainder-at-target exit."""
    side = plan["side"]
    half_price = (
        plan["entry_fill"] + plan["half_at_r"] * plan["price_risk"]
        if side == "long"
        else plan["entry_fill"] - plan["half_at_r"] * plan["price_risk"]
    )
    half_fill = _fill_at_exit(half_price, side, plan["slippage_bps"])
    target_fill = _fill_at_exit(target, side, plan["slippage_bps"])
    half_quantity = quantity // 2
    remainder_quantity = quantity - half_quantity
    exit_fills = [
        (half_fill, half_quantity),
        (target_fill, remainder_quantity),
    ]
    charges = ledger.equity_settlement_charges(
        plan["entry_fill"], quantity, exit_fills, rates, side=side
    )
    gross = 0.0
    for fill, leg_quantity in exit_fills:
        gross += (
            (fill - plan["entry_fill"]) * leg_quantity
            if side == "long"
            else (plan["entry_fill"] - fill) * leg_quantity
        )
    return gross - charges["total"]


def _cost_aware_target(
    plan: dict[str, Any], quantity: int, rates: dict[str, float], config: dict[str, Any]
) -> float | None:
    minimum_rr = _number(config, "risk.min_net_reward_risk")
    net_risk = _max_loss(plan, quantity, rates)
    required = minimum_rr * net_risk
    initial_distance = abs(plan["target"] - plan["entry_fill"])
    if _net_reward(plan, quantity, plan["target"], rates) >= required:
        return plan["target"]

    def price_at(distance: float) -> float:
        if plan["side"] == "long":
            return plan["entry_fill"] + distance
        return plan["entry_fill"] - distance

    low = initial_distance
    maximum_distance = (
        plan["entry_fill"]
        * _number(config, "exit.target_search_max_pct")
        / 100.0
    )
    if initial_distance > maximum_distance:
        return None
    high = maximum_distance
    if _net_reward(plan, quantity, price_at(high), rates) < required:
        return None
    for _ in range(80):
        middle = (low + high) / 2.0
        if _net_reward(plan, quantity, price_at(middle), rates) >= required:
            high = middle
        else:
            low = middle
    return price_at(high)


def _build_plan(
    candidate: EquityCandidate,
    signal: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any] | None:
    side = signal["side"]
    slippage_bps = _number(config, "charges.slippage_bps")
    slip = slippage_bps / 10_000.0
    quote = float(candidate.ask if side == "long" else candidate.bid)
    entry_fill = quote * (1.0 + slip) if side == "long" else quote * (1.0 - slip)
    if entry_fill <= 0:
        return None
    stop_cap = entry_fill * _number(config, "exit.stop_cap_pct") / 100.0
    structural = float(signal["structural_stop"])
    atr_stop = (
        entry_fill - signal["atr"] * _number(config, "exit.atr_stop_multiple")
        if side == "long"
        else entry_fill + signal["atr"] * _number(config, "exit.atr_stop_multiple")
    )
    structural_distance = abs(entry_fill - structural)
    atr_distance = abs(entry_fill - atr_stop)
    if (
        0 < structural_distance <= stop_cap
        and ((side == "long" and structural < entry_fill)
             or (side == "short" and structural > entry_fill))
    ):
        stop = structural
        stop_source = "structural"
    elif (
        0 < atr_distance <= stop_cap
        and ((side == "long" and atr_stop < entry_fill)
             or (side == "short" and atr_stop > entry_fill))
    ):
        stop = atr_stop
        stop_source = "atr"
    else:
        return None
    price_risk = abs(entry_fill - stop)
    target_r = _number(config, "exit.target_r")
    target = (
        entry_fill + target_r * price_risk
        if side == "long"
        else entry_fill - target_r * price_risk
    )
    return {
        "entry_fill": entry_fill,
        "entered_at": signal["at"],
        "stop": stop,
        "stop_source": stop_source,
        "target": target,
        "side": side,
        "slippage_bps": slippage_bps,
        "price_risk": price_risk,
        "half_at_r": _number(config, "exit.half_at_r"),
        "trail_ema_period": _integer(config, "exit.trail_ema_period"),
        "flat_by": trading.require(config, "session.flat_by"),
    }


def _exit_unavailable(
    reason: str, missing_fields: list[str], quantity: int
) -> dict[str, Any]:
    return {
        "state": "unavailable",
        "reason": [reason],
        "missing_fields": missing_fields,
        "legs": [],
        "remaining_quantity": quantity,
    }


def evaluate_equity_exit(
    plan: dict[str, Any],
    quantity: int,
    candles: tuple[Candle, ...] | list[Candle],
    config: dict[str, Any],
    rates: dict[str, float],
    as_of: datetime,
) -> dict[str, Any]:
    """Evaluate the declared paper exit from complete five-minute bars.

    The evaluator is observation-only. It returns a settled paper row but
    never submits, modifies, or cancels an order.
    """
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 2:
        raise ValueError("equity exit quantity must be at least two shares")
    side = plan.get("side")
    if side not in ("long", "short"):
        raise ValueError("equity exit side must be long or short")
    if not isinstance(as_of, datetime) or as_of.tzinfo is None:
        return _exit_unavailable(
            "exit_candles_unavailable", ["exit_as_of_timezone"], quantity
        )
    entered_at = _aware_datetime(plan.get("entered_at"))
    if entered_at is None:
        return _exit_unavailable(
            "invalid_exit_plan", ["entry_timestamp"], quantity
        )
    try:
        entry_fill = float(plan.get("entry_fill"))
        original_stop = float(plan.get("stop"))
        target = float(plan.get("target"))
        price_risk = float(plan.get("price_risk"))
        half_at_r = float(plan.get("half_at_r"))
        slippage_bps = float(plan.get("slippage_bps"))
        trail_ema_period = int(plan.get("trail_ema_period"))
    except (TypeError, ValueError):
        return _exit_unavailable("invalid_exit_plan", ["exit_plan"], quantity)
    numeric_plan = (
        entry_fill,
        original_stop,
        target,
        price_risk,
        half_at_r,
        slippage_bps,
    )
    if (
        not all(math.isfinite(value) for value in numeric_plan)
        or entry_fill <= 0
        or price_risk <= 0
        or half_at_r <= 0
        or slippage_bps < 0
        or trail_ema_period < 1
        or (
            side == "long"
            and not (original_stop < entry_fill < target)
        )
        or (
            side == "short"
            and not (target < entry_fill < original_stop)
        )
    ):
        return _exit_unavailable("invalid_exit_plan", ["exit_plan"], quantity)
    timezone = ZoneInfo(trading.require(config, "session.timezone"))
    bars, missing = _local_candles(
        candles,
        timezone,
        _clock(config, "session.market_open"),
        as_of,
    )
    if missing:
        return _exit_unavailable("exit_candles_unavailable", missing, quantity)
    session_bars = bars
    bars = [
        candle for candle in session_bars
        if candle.timestamp >= entered_at
    ]
    if not bars:
        return _exit_unavailable(
            "exit_candles_unavailable", ["post_entry_candles"], quantity
        )

    half_price = (
        entry_fill + half_at_r * price_risk
        if side == "long"
        else entry_fill - half_at_r * price_risk
    )
    flat_by = _clock(config, "session.flat_by")
    remaining = quantity
    half_done = False
    legs: list[dict[str, Any]] = []
    reasons: list[str] = []

    def add_exit(raw_price: float, leg_quantity: int, reason: str, at: datetime) -> None:
        nonlocal remaining
        if leg_quantity <= 0:
            return
        fill = _fill_at_exit(raw_price, side, slippage_bps)
        legs.append({
            "at": at.isoformat(),
            "price": raw_price,
            "fill": fill,
            "quantity": leg_quantity,
            "reason": reason,
        })
        remaining -= leg_quantity
        if reason not in reasons:
            reasons.append(reason)

    for candle in bars:
        candle_close = candle.timestamp + timedelta(minutes=5)
        if candle.timestamp.time().replace(tzinfo=None) >= flat_by:
            add_exit(candle.open, remaining, "flat_by", candle.timestamp)
            break

        if not half_done:
            stop_hit = (
                candle.low <= original_stop
                if side == "long"
                else candle.high >= original_stop
            )
            if stop_hit:
                raw_stop = (
                    min(candle.open, original_stop)
                    if side == "long"
                    else max(candle.open, original_stop)
                )
                add_exit(raw_stop, remaining, "stop", candle_close)
                break
            half_hit = (
                candle.high >= half_price
                if side == "long"
                else candle.low <= half_price
            )
            if half_hit:
                raw_half = (
                    max(candle.open, half_price)
                    if side == "long"
                    else min(candle.open, half_price)
                )
                half_quantity = quantity // 2
                add_exit(raw_half, half_quantity, "half_at_1_5r", candle_close)
                half_done = True
        else:
            prior_closes = [
                item.close for item in session_bars
                if item.timestamp < candle.timestamp
            ]
            trail = _ema(prior_closes, trail_ema_period)
            if trail is None:
                trail = entry_fill
            trailing_stop = (
                max(entry_fill, trail)
                if side == "long"
                else min(entry_fill, trail)
            )
            stop_hit = (
                candle.low <= trailing_stop
                if side == "long"
                else candle.high >= trailing_stop
            )
            if stop_hit:
                raw_fill = (
                    min(candle.open, trailing_stop)
                    if side == "long"
                    else max(candle.open, trailing_stop)
                )
                add_exit(raw_fill, remaining, "ema9_trail", candle_close)
                break

        if remaining:
            target_hit = (
                candle.high >= target
                if side == "long"
                else candle.low <= target
            )
            if target_hit:
                add_exit(target, remaining, "target", candle_close)
                break

        if remaining and candle_close.time().replace(tzinfo=None) >= flat_by:
            add_exit(candle.close, remaining, "flat_by", candle_close)
            break

    if remaining:
        return {
            "state": "open",
            "side": side,
            "entered_at": entered_at.isoformat(),
            "quantity": quantity,
            "remaining_quantity": remaining,
            "legs": legs,
            "reasons": reasons,
        }

    exit_fills = [(leg["fill"], leg["quantity"]) for leg in legs]
    charges = ledger.equity_settlement_charges(
        entry_fill, quantity, exit_fills, rates, side=side
    )
    gross = 0.0
    for leg in legs:
        gross += (
            (leg["fill"] - entry_fill) * leg["quantity"]
            if side == "long"
            else (entry_fill - leg["fill"]) * leg["quantity"]
        )
    return {
        "state": "closed",
        "side": side,
        "entered_at": entered_at.isoformat(),
        "exited_at": legs[-1]["at"],
        "quantity": quantity,
        "remaining_quantity": 0,
        "legs": legs,
        "reasons": reasons,
        "charges": charges,
        "gross_pnl_inr": gross,
        "net_pnl_inr": gross - charges["total"],
    }


def _size(
    plan: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any] | None:
    rates = _rates(config)
    risk_budget = _number(config, "capital.risk_per_trade_inr")
    target_notional = _number(config, "capital.target_notional_inr")
    tolerance = _number(config, "capital.notional_tolerance_pct") / 100.0
    minimum_notional = target_notional * (1.0 - tolerance)
    maximum_notional = target_notional * (1.0 + tolerance)
    maximum_notional = min(
        maximum_notional,
        _number(config, "capital.paper_capital_inr")
        * _number(config, "capital.max_position_notional_multiple"),
    )
    maximum_quantity = int(
        Decimal(str(maximum_notional)) // Decimal(str(plan["entry_fill"]))
    )
    if maximum_quantity < 1:
        return None

    low, high = 1, maximum_quantity
    risk_quantity = 0
    while low <= high:
        middle = (low + high) // 2
        if _max_loss(plan, middle, rates) <= risk_budget:
            risk_quantity = middle
            low = middle + 1
        else:
            high = middle - 1
    if risk_quantity < 2:
        return None
    quantity = risk_quantity
    notional = quantity * plan["entry_fill"]
    target = _cost_aware_target(plan, quantity, rates, config)
    if target is None:
        return None
    plan["target"] = target
    net_risk = _max_loss(plan, quantity, rates)
    net_reward = _net_reward(plan, quantity, target, rates)
    reward_risk = net_reward / net_risk if net_risk > 0 else None
    if reward_risk is None or reward_risk < _number(config, "risk.min_net_reward_risk"):
        return None
    return {
        "quantity": quantity,
        "notional_inr": notional,
        "notional_target_met": minimum_notional <= notional <= maximum_notional,
        "planned_loss_inr": net_risk,
        "net_reward_at_target_inr": net_reward,
        "net_reward_risk": reward_risk,
    }


def evaluate_lab(
    candidates: list[EquityCandidate],
    market: MarketContext,
    config: dict[str, Any],
    risk_state: RiskState | None,
) -> dict[str, Any]:
    """Evaluate one paper session; no state is mutated and no order is emitted."""
    state = risk_state
    missing_risk_state = (
        ["risk_state"] if not isinstance(state, RiskState) else _risk_state_missing(state)
    )
    session_timezone = ZoneInfo(trading.require(config, "session.timezone"))
    local_session_date = (
        market.at.astimezone(session_timezone).date()
        if isinstance(market.at, datetime) and market.at.tzinfo is not None
        else None
    )
    session_label = (
        local_session_date.isoformat()
        if local_session_date is not None
        else market.at.date().isoformat()
    )
    if missing_risk_state:
        return unavailable_state(
            config,
            "risk state is unavailable",
            missing_risk_state,
            session_date=session_label,
        )
    scope_missing: list[str] = []
    if local_session_date is not None:
        expected_week_start = local_session_date - timedelta(
            days=local_session_date.weekday()
        )
        if state.session_date != local_session_date:
            scope_missing.append("risk_session_date")
        if state.week_start != expected_week_start:
            scope_missing.append("risk_week_start")
    if scope_missing:
        return unavailable_state(
            config,
            "risk state is unavailable",
            scope_missing,
            session_date=session_label,
        )
    remaining_trades = _integer(config, "selection.max_trades_per_day") - state.trades_today
    if remaining_trades < 1:
        return {
            "state": "no_trade",
            "mode": "paper",
            "live_generation_enabled": False,
            "date": session_label,
            "reason": ["max_trades_per_day"],
            "missing_fields": [],
            "signals": [],
            "metrics": {"closed_trades": 0, "net_pnl_inr": 0.0, "net_expectancy": None},
        }
    market_reading = _market_reading(market, config)
    if market_reading["missing"]:
        return unavailable_state(
            config,
            "required market data is unavailable",
            market_reading["missing"],
            session_date=session_label,
        )
    if market_reading["blocked"]:
        return {
            "state": "no_trade",
            "mode": "paper",
            "live_generation_enabled": False,
            "date": session_label,
            "reason": market_reading["blocked"],
            "missing_fields": [],
            "signals": [],
            "metrics": {"closed_trades": 0, "net_pnl_inr": 0.0, "net_expectancy": None},
        }
    if not candidates:
        return unavailable_state(
            config,
            "index constituent universe is unavailable",
            ["universe_members"],
            session_date=session_label,
        )

    eligible: list[tuple[EquityCandidate, dict[str, Any]]] = []
    rejected: list[dict[str, Any]] = []
    missing_fields: set[str] = set()
    missing_any = False
    seen_symbols: set[str] = set()
    for candidate in candidates:
        if candidate.symbol in seen_symbols:
            rejected.append({"symbol": candidate.symbol, "reasons": ["duplicate_symbol"]})
            continue
        seen_symbols.add(candidate.symbol)
        reading = _candidate_reading(candidate, config, market.at)
        expected_index = market_reading["universe_by_symbol"].get(candidate.symbol)
        if expected_index is None:
            reading["blocked"].append("outside_universe")
        elif candidate.index != expected_index:
            reading["blocked"].append("universe_index_mismatch")
        if reading["missing"]:
            missing_any = True
            missing_fields.update(reading["missing"])
            rejected.append({"symbol": candidate.symbol, "reasons": reading["missing"]})
        elif reading["blocked"]:
            rejected.append({"symbol": candidate.symbol, "reasons": reading["blocked"]})
        else:
            eligible.append((candidate, reading))
    if missing_any:
        return unavailable_state(
            config,
            "candidate data is unavailable",
            sorted(missing_fields),
            rejected,
            session_date=session_label,
        )
    eligible.sort(key=lambda item: (
        -abs(float(item[0].gap_pct)),
        -float(item[0].pre_open_volume),
        -float(item[0].relative_volume),
        item[0].symbol,
    ))
    retained = eligible[: _integer(config, "selection.retain_count")]
    if not retained:
        return {
            "state": "no_trade",
            "mode": "paper",
            "live_generation_enabled": False,
            "date": session_label,
            "reason": ["no_candidate_passed_morning_filters"],
            "missing_fields": [],
            "signals": [],
            "rejected": rejected,
            "metrics": {"closed_trades": 0, "net_pnl_inr": 0.0, "net_expectancy": None},
        }

    signals: list[dict[str, Any]] = []
    for candidate, reading in retained:
        signal = _signal(candidate, reading, market_reading, config)
        if signal is None:
            rejected.append({"symbol": candidate.symbol, "reasons": ["no_setup"]})
            continue
        if market_reading["direction"] == 0 or (
            trading.require(config, "market_stay_out.require_nifty_direction_agreement") is True
            and ((signal["side"] == "long" and market_reading["direction"] < 0)
                 or (signal["side"] == "short" and market_reading["direction"] > 0))
        ):
            rejected.append({"symbol": candidate.symbol, "reasons": ["nifty_disagreement"]})
            continue
        plan = _build_plan(candidate, signal, config)
        if plan is None:
            rejected.append({"symbol": candidate.symbol, "reasons": ["no_stop_inside_cap"]})
            continue
        at = datetime.fromisoformat(signal["at"])
        risk_reasons = _risk_reasons(state, candidate, signal["side"], at, config)
        if risk_reasons:
            rejected.append({"symbol": candidate.symbol, "reasons": risk_reasons})
            continue
        sizing = _size(plan, config)
        if sizing is None:
            rejected.append({"symbol": candidate.symbol, "reasons": ["risk_sized_quantity_unavailable"]})
            continue
        if signal["side"] == "short" and (
            candidate.available_inventory is None
            or candidate.available_inventory < sizing["quantity"]
        ):
            rejected.append({"symbol": candidate.symbol, "reasons": ["insufficient_broker_inventory"]})
            continue
        signals.append({
            "symbol": candidate.symbol,
            "index": candidate.index,
            "setup": signal["setup"],
            "side": signal["side"],
            "at": signal["at"],
            "entry": plan["entry_fill"],
            "stop": plan["stop"],
            "stop_source": plan["stop_source"],
            "target": plan["target"],
            "quantity": sizing["quantity"],
            "notional_inr": sizing["notional_inr"],
            "notional_target_met": sizing["notional_target_met"],
            "planned_loss_inr": sizing["planned_loss_inr"],
            "net_reward_at_target_inr": sizing["net_reward_at_target_inr"],
            "net_reward_risk": sizing["net_reward_risk"],
            "exit": {
                "half_at_r": plan["half_at_r"],
                "half_quantity": sizing["quantity"] // 2,
                "remainder_quantity": sizing["quantity"] - sizing["quantity"] // 2,
                "breakeven_after": plan["half_at_r"],
                "trail_ema_period": plan["trail_ema_period"],
                "flat_by": plan["flat_by"],
            },
            "inventory_assumption": "confirmed_broker_inventory_required" if signal["side"] == "short" else None,
        })
        if len(signals) >= remaining_trades:
            break
    if not signals:
        return {
            "state": "no_trade",
            "mode": "paper",
            "live_generation_enabled": False,
            "date": session_label,
            "reason": ["no_setup_passed"],
            "missing_fields": [],
            "signals": [],
            "rejected": rejected,
            "metrics": {"closed_trades": 0, "net_pnl_inr": 0.0, "net_expectancy": None},
        }
    return {
        "state": "paper_signal",
        "mode": "paper",
        "live_generation_enabled": False,
        "date": session_label,
        "reason": [],
        "missing_fields": [],
        "signals": signals,
        "rejected": rejected,
        "metrics": {"closed_trades": 0, "net_pnl_inr": 0.0, "net_expectancy": None},
    }


def unavailable_state(
    config: dict[str, Any],
    reason: str,
    missing_fields: list[str] | None = None,
    rejected: list[dict[str, Any]] | None = None,
    session_date: str | None = None,
) -> dict[str, Any]:
    """The honest publication shape when a required feed is absent."""
    state = {
        "state": "unavailable",
        "mode": trading.require(config, "mode.status"),
        "live_generation_enabled": trading.require(config, "mode.live_generation_enabled"),
        "reason": [reason],
        "missing_fields": sorted(set(missing_fields or [])),
        "signals": [],
        "rejected": rejected or [],
        "metrics": {"closed_trades": None, "net_pnl_inr": None, "net_expectancy": None},
    }
    if session_date is not None:
        state["date"] = session_date
    return state


def summarize_evidence(rows: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    """Summarise append-only paper evidence without ever granting live status.

    A later unavailable snapshot must not erase a known closed-trade metric
    from the same session. Metrics therefore use the latest *known* value for
    each date; a later explicit correction still replaces an earlier value.
    """
    def timestamp_key(value: Any) -> datetime:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return datetime.min.replace(tzinfo=timezone.utc)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    grouped: dict[str, list[tuple[datetime, int, dict[str, Any]]]] = {}
    for index, row in enumerate(rows):
        try:
            session_date = date.fromisoformat(str(row.get("date") or ""))
        except ValueError:
            continue
        grouped.setdefault(session_date.isoformat(), []).append(
            (timestamp_key(row.get("generated_at")), index, row)
        )

    dates = sorted(grouped)
    latest_metrics: dict[str, dict[str, float]] = {}
    for session_date in dates:
        values: dict[str, float] = {}
        for _, _, row in sorted(grouped[session_date]):
            metrics = row.get("metrics") or {}
            closed = metrics.get("closed_trades")
            if (
                isinstance(closed, (int, float))
                and not isinstance(closed, bool)
                and math.isfinite(float(closed))
                and closed >= 0
            ):
                values["closed_trades"] = float(closed)
            net = metrics.get("net_pnl_inr")
            if (
                isinstance(net, (int, float))
                and not isinstance(net, bool)
                and math.isfinite(float(net))
            ):
                values["net_pnl_inr"] = float(net)
        latest_metrics[session_date] = values

    metrics_complete = bool(dates) and all(
        "closed_trades" in latest_metrics[session_date]
        and "net_pnl_inr" in latest_metrics[session_date]
        for session_date in dates
    )
    trading_days = len(dates)
    closed = (
        int(sum(latest_metrics[session_date]["closed_trades"] for session_date in dates))
        if metrics_complete
        else None
    )
    net = (
        sum(latest_metrics[session_date]["net_pnl_inr"] for session_date in dates)
        if metrics_complete
        else None
    )
    expectancy = net / closed if metrics_complete and closed else None
    window_days = (
        (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days + 1
        if dates
        else 0
    )
    research_gate = (
        metrics_complete
        and window_days >= _integer(config, "paper.min_calendar_days")
        and closed is not None
        and closed >= _integer(config, "paper.min_closed_trades")
        and expectancy is not None
        and expectancy > 0.0
    )
    return {
        "trading_days": trading_days,
        "evidence_window_days": window_days,
        "metrics_complete": metrics_complete,
        "closed_trades": closed,
        "net_pnl_inr": net,
        "net_expectancy": expectancy,
        "research_gate_passed": research_gate,
        "live_trading_enabled": False,
        "verdict": "paper_only" if not research_gate else "paper_gate_passed_still_no_live_path",
        "reason": (
            "minimum paper window or positive after-cost expectancy not met"
            if not research_gate
            else "research gate passed; this repository still has no live-order path"
        ),
    }
