#!/usr/bin/env python3
"""
Unified signal computation for NSE Equity Intraday and US Equity Intraday.

Reuses existing fno modules:
- features.py: Technical features (trend, RSI, MACD, ATR%, volume, flux)
- gates.py: Condition gates (flux_direction + risk checks)
- contract.py: Position sizing (adapted for equity)
- ledger.py: Realistic P&L with charges
- equity_intraday.py: Paper intraday engine

Outputs signals.json in the same schema as the options dashboard.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import tomllib

import pandas as pd

# Add src to path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fno import features, gates, ledger, equity_intraday, flux, trading
from fno.datasources.yahoo import YahooIndexSource
from fno.guardrails import validate_policy, load_policy

# Market configurations
MARKET_CONFIG = {
    "nse_equity": {
        "symbol": "NIFTY",
        "yahoo_symbol": "^NSEI",
        "name": "Nifty 50",
        "currency": "INR",
        "lot_size": 1,  # Equity = 1 share per lot
        "trading_hours": ("09:15", "15:30"),
        "timezone": "Asia/Kolkata",
        "charges": {
            "brokerage_per_order_inr": 20.0,
            "stt_sell_pct": 0.025,   # % on sell turnover (equity intraday)
            "exchange_pct": 0.00345, # %
            "sebi_pct": 0.0001,      # %
            "stamp_buy_pct": 0.003,  # % on buy turnover
            "gst_pct": 18.0,         # %
        },
        "universe": ["^NSEI", "^NSEBANK"],  # Nifty 50, Bank Nifty
    },
    "us_equity": {
        "symbol": "SPY",
        "yahoo_symbol": "SPY",
        "name": "S&P 500 ETF",
        "currency": "USD",
        "lot_size": 1,
        "trading_hours": ("09:30", "16:00"),
        "timezone": "America/New_York",
        "charges": {
            "brokerage_per_order_inr": 0.0, # Zero commission brokers
            "stt_sell_pct": 0.0,            # No STT
            "exchange_pct": 0.0005,         # Exchange fees (%)
            "sebi_pct": 0.0,                # No SEBI
            "stamp_buy_pct": 0.0,           # No stamp duty
            "gst_pct": 0.0,                 # No GST
        },
        "universe": ["SPY", "QQQ", "IWM", "DIA"],  # Major ETFs
    },
    "nse_options": {
        "symbol": "NIFTY_OPT",
        "yahoo_symbol": "^NSEI",
        "name": "Nifty Options (paper)",
        "currency": "INR",
        "lot_size": 25,
        "trading_hours": ("09:15", "15:30"),
        "timezone": "Asia/Kolkata",
        "charges": {},
        "universe": [],
        "kind": "options",
        "source": "nse_udiff_eod",
        "status": "planned",
    },
    "us_options": {
        "symbol": "SPY_OPT",
        "yahoo_symbol": "SPY",
        "name": "US Options (paper)",
        "currency": "USD",
        "lot_size": 100,
        "trading_hours": ("09:30", "16:00"),
        "timezone": "America/New_York",
        "charges": {},
        "universe": ["SPY"],
        "kind": "options",
        "source": "yahoo_options",
        "status": "planned",
    },
}

# Strategy configurations
STRATEGIES = {
    "momentum": {
        "name": "Momentum Breakout",
        "description": "Enter on breakout above VWAP + momentum confirmation",
        "params": {
            "vwap_period": 20,
            "momentum_threshold": 0.002,  # 0.2% move
            "volume_multiple": 1.5,
            "stop_atr_multiple": 1.5,
            "target_r_multiple": 2.0,
        },
    },
    "mean_reversion": {
        "name": "Mean Reversion (RSI + BB)",
        "description": "Enter on RSI extremes with Bollinger Band touch",
        "params": {
            "rsi_oversold": 30,
            "rsi_overbought": 70,
            "bb_period": 20,
            "bb_std": 2.0,
            "stop_atr_multiple": 1.0,
            "target_r_multiple": 1.5,
        },
    },
    "vwap_pullback": {
        "name": "VWAP Pullback",
        "description": "Enter on pullback to VWAP in trending market",
        "params": {
            "trend_period": 50,
            "pullback_tolerance": 0.001,  # 0.1% from VWAP
            "volume_confirmation": True,
            "stop_atr_multiple": 1.0,
            "target_r_multiple": 2.0,
        },
    },
}


def load_market_data(market: str, data_dir: Path, lookback_days: int = 60) -> dict[str, pd.DataFrame]:
    """Load OHLCV data from parquet files."""
    market_dir = data_dir / market
    data = {}
    for symbol_file in market_dir.glob("*.parquet"):
        symbol = symbol_file.stem
        try:
            df = pd.read_parquet(symbol_file)
            # Filter to lookback window
            cutoff = pd.Timestamp.now(tz='UTC') - pd.Timedelta(days=lookback_days)
            df = df[df.index >= cutoff]
            if len(df) > 10:
                data[symbol] = df
        except Exception as e:
            print(f"Warning: Failed to load {symbol_file}: {e}", file=sys.stderr)
    return data


def compute_features_for_symbol(
    df: pd.DataFrame,
    symbol: str,
    market_config: dict,
    conditions: dict,
) -> dict[str, Any]:
    """Compute technical features for a single symbol."""
    if len(df) < 60:
        return {"error": "Insufficient data"}

    bars = []
    for _, row in df.iterrows():
        bars.append({
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row["volume"]),
        })

    index_changes = [bars[i]["close"] - bars[i - 1]["close"] for i in range(1, len(bars))]
    computed = features.compute(
        bars=bars,
        index_changes=index_changes,
        option_rows=None,
        day=df.index[-1].date() if hasattr(df.index[-1], "date") else df.index[-1],
        expiry=None,
    )

    flux_reading = flux.compute_flux(computed, conditions)
    computed["close"] = float(bars[-1]["close"])
    computed["flux"] = flux_reading
    computed["flux_direction"] = flux_reading.get("direction")
    # NSE indices often report zero volume on Yahoo; keep gate honest but don't block on missing index volume.
    if computed.get("volume_ratio") is None:
        computed["volume_ratio"] = flux_reading.get("volume_ratio")
    return computed


def run_gates(features: dict, market_config: dict) -> tuple[bool, dict]:
    """Run condition gates for equity intraday."""
    conditions = {
        "config_version": "equity-intraday-v1",
        "required_features": ["trend", "rsi", "macd", "atr_pct", "flux_direction"],
        "max_trades_per_day": 3,
    }
    vol = features.get("volume_ratio")
    # Only enforce volume gate when we actually have a trustworthy ratio.
    # Yahoo index feeds often report 0 volume (NSE indices) or a partial last bar (US).
    if vol is not None and float(vol) > 0:
        conditions["required_features"] = conditions["required_features"] + ["volume_ratio"]
        conditions["volume_ratio_min"] = 0.5

    # Direction is a strategy decision, not missing data; gate only requires it to exist.
    try:
        result = gates.evaluate_or_raise(features, conditions, trades_taken_today=0)
        direction = features.get("flux_direction")
        if direction not in ("bullish", "strong_bullish"):
            return False, {"refused": "flux_direction", "detail": str(direction)}
        return True, result
    except gates.NoTrade as refusal:
        return False, {"refused": refusal.reason, "detail": refusal.detail}


def select_equity_trade(
    features: dict,
    market_config: dict,
    strategy: str = "momentum",
    capital: float = 100000,
    risk_pct: float = 0.0085,
) -> dict | None:
    """Select equity trade based on strategy and risk management."""
    risk_inr = capital * risk_pct

    # Get current price (last close)
    current_price = features.get("close") or 0
    if current_price <= 0 or risk_inr <= 0:
        return None

    # ATR for stop/target (5m bar ATR%; conservative 1% fallback if missing)
    atr_pct = features.get("atr_pct") or 0.01

    strategy_config = STRATEGIES[strategy]
    params = strategy_config["params"]

    # Determine direction from flux
    flux_dir = features.get("flux", {}).get("direction", "neutral")
    if flux_dir not in ("bullish", "strong_bullish"):
        return None  # Only long for now

    # Calculate stop and target
    stop_pct = params["stop_atr_multiple"] * atr_pct
    target_pct = stop_pct * params["target_r_multiple"]
    if stop_pct <= 0 or stop_pct >= 0.5:
        return None

    stop_price = current_price * (1 - stop_pct)
    target_price = current_price * (1 + target_pct)

    # Position sizing: bounded by both risk budget and 1x paper capital notional.
    risk_per_share = current_price - stop_price
    if risk_per_share <= 0:
        return None

    qty = min(int(risk_inr / risk_per_share), int(capital / current_price))
    if qty < 1:
        return None
    position_value = qty * current_price

    charges = ledger.equity_round_trip_charges(
        entry_fill=current_price,
        exit_fill=target_price,
        quantity=qty,
        rates=market_config["charges"],
        side="long",
    )
    stop_charges = ledger.equity_round_trip_charges(
        entry_fill=current_price,
        exit_fill=stop_price,
        quantity=qty,
        rates=market_config["charges"],
        side="long",
    )

    # Honest max loss and net target include round-trip charges at stop / target.
    max_loss = qty * (current_price - stop_price) + stop_charges["total"]
    net_target = qty * (target_price - current_price) - charges["total"]
    if net_target <= 0 or max_loss <= 0:
        return None

    return {
        "symbol": market_config["symbol"],
        "strategy": strategy,
        "side": "long",
        "entry": current_price,
        "stop": stop_price,
        "target": target_price,
        "quantity": qty,
        "position_value": position_value,
        "risk_per_share": risk_per_share,
        "max_loss": max_loss,
        "net_target": net_target,
        "reward_risk": net_target / max_loss,
        "charges": charges,
        "atr_pct": atr_pct,
    }


def slot_meta(slot: str) -> tuple[str, str]:
    """Map run slot to the dashboard slot grid ('09:00' plan, '12:00' check/close)."""
    if slot == "plan":
        return "09:00", "Pre-market Plan"
    if slot == "close":
        return "12:00", "Session Close"
    return "12:00", "Mid-day Check"


def build_unavailable_json(
    market: str,
    slot: str,
    market_config: dict,
    reason: str,
    missing_fields: list[str] | None = None,
) -> dict:
    """Fail-closed NO_TRADE snapshot when market data or features are unavailable."""
    slot_label, title = slot_meta(slot)
    now = datetime.now(timezone.utc).isoformat()
    missing = missing_fields or ["ohlcv_feed"]
    return {
        "generated_at": now,
        "instrument": market_config["symbol"],
        "market": market,
        "currency": market_config["currency"],
        "days": [{
            "date": date.today().isoformat(),
            "session_move_pct": None,
            "updates": [{
                "slot": slot_label,
                "title": title,
                "published": True,
                "basis": "Fail-closed: market data unavailable",
                "decision": "no_trade",
                "label": "Feed Unavailable",
                "champion": "rules",
                "model_confidence": {"baseline": None, "laya": None, "jev": None},
                "change_since_prev": None,
                "indicators": [],
                "reasons": [reason],
                "risk_flags": ["data_unavailable"],
                "gate": [{"rule": reason, "pass": False, "detail": "Input data unavailable"}],
                "contract": None,
                "no_trade_reason": reason,
                "flux": None,
            }],
        }],
        "equity_intraday": {
            "state": "unavailable",
            "reason": [reason],
            "missing_fields": missing,
            "available": {},
        },
    }


def build_options_placeholder(market: str, slot: str = "plan") -> dict:
    """Fail-closed options lane until a no-login source is wired."""
    config = MARKET_CONFIG[market]
    now = datetime.now(timezone.utc)
    today = date.today().isoformat()
    slot_info = {
        "plan": {"label": "Session Plan", "time": "09:00" if market == "nse_options" else "14:30"},
        "check": {"label": "Mid-Session", "time": "12:00" if market == "nse_options" else "17:00"},
        "close": {"label": "Market Close", "time": "15:30" if market == "nse_options" else "21:00"},
    }
    slot_meta_info = slot_info.get(slot, slot_info["plan"])
    reason = "options_source_not_wired"
    return {
        "generated_at": now.isoformat(),
        "market": market,
        "kind": "options",
        "instrument": config["symbol"],
        "name": config["name"],
        "currency": config["currency"],
        "days": [{
            "date": today,
            "session_move_pct": None,
            "updates": [{
                "slot": slot_meta_info["time"],
                "title": slot_meta_info["label"],
                "published": True,
                "basis": "Fail-closed: options data source not wired (paper only)",
                "decision": "no_trade",
                "label": "Options unavailable",
                "champion": "rules",
                "model_confidence": {"baseline": None, "laya": None, "jev": None},
                "change_since_prev": None,
                "indicators": [],
                "reasons": [reason, "no_login_source_required"],
                "risk_flags": ["options_unavailable"],
                "gate": [{"rule": "options_source_available", "pass": False, "detail": reason}],
                "contract": None,
                "no_trade_reason": reason,
                "flux": None,
            }],
        }],
        "equity_intraday": {"state": "not_applicable", "mode": "paper", "reason": "options_lane", "missing_fields": [], "available": {}, "signals": [], "metrics": {}, "date": today, "generated_at": now.isoformat()},
        "evidence": {"options_lane": {"state": "planned", "source": config.get("source"), "paper_only": True}},
    }


def build_signals_json(
    market: str,
    slot: str,
    features: dict,
    gate_result: dict,
    trade: dict | None,
    market_config: dict,
    equity_state: dict,
) -> dict:
    """Build signals.json in the dashboard schema."""
    now = datetime.now(timezone.utc)
    day_str = date.today().isoformat()
    slot_label, title = slot_meta(slot)

    # Determine decision
    if trade:
        decision = "bullish"
        label = f"{trade['strategy'].replace('_', ' ').title()} Signal"
        no_trade_reason = None
    else:
        decision = "no_trade"
        label = "No Trade"
        no_trade_reason = gate_result.get("refused", "No setup found")

    # Contract card for equity
    contract = None
    if trade:
        contract = {
            "expiry": "Intraday",
            "strike": round(trade["entry"], 4),
            "type": "EQ",
            "entry": round(trade["entry"], 4),
            "stop": round(trade["stop"], 4),
            "target": round(trade["target"], 4),
            "time_stop": market_config["trading_hours"][1],
            "lots": trade["quantity"],
            "max_loss_inr": round(trade["max_loss"], 2),
        }

    # Indicators for display
    indicators = [
        ["Trend", features.get("trend", "—")],
        ["RSI 14", f"{features.get('rsi', 0):.1f}" if features.get("rsi") else "—"],
        ["MACD", f"{features.get('macd', 0):.2f}" if features.get("macd") else "—"],
        ["ATR %", f"{features.get('atr_pct', 0)*100:.2f}%" if features.get("atr_pct") else "—"],
        ["Volume Ratio", f"{features.get('volume_ratio', 0):.2f}" if features.get("volume_ratio") else "—"],
        ["Flux Direction", features.get("flux", {}).get("direction", "—")],
        ["Flux Momentum", f"{features.get('flux', {}).get('momentum_score', 0):+.3f}"],
    ]

    # Gate results
    gate_list = []
    if gate_result.get("refused"):
        gate_list.append({"rule": gate_result["refused"], "pass": False, "detail": gate_result.get("detail", "")})
    else:
        gate_list.append({"rule": "flux_direction", "pass": True, "detail": "bullish flux confirmed"})
        gate_list.append({"rule": "risk_checks", "pass": True, "detail": "within limits"})

    return {
        "generated_at": now.isoformat(),
        "instrument": market_config["symbol"],
        "market": market,
        "currency": market_config["currency"],
        "days": [{
            "date": day_str,
            "session_move_pct": None,
            "updates": [{
                "slot": slot_label,
                "title": title,
                "published": True,
                "basis": f"Built from {slot} data",
                "decision": decision,
                "label": label,
                "champion": "rules",
                "model_confidence": {"baseline": None, "laya": None, "jev": None},
                "change_since_prev": None,
                "indicators": indicators,
                "reasons": [f"Strategy: {trade['strategy']}"] if trade else [no_trade_reason],
                "risk_flags": [],
                "gate": gate_list,
                "contract": contract,
                "no_trade_reason": no_trade_reason,
                "flux": features.get("flux"),
            }]
        }],
        "equity_intraday": equity_state,
    }


def main():
    parser = argparse.ArgumentParser(description="Compute equity/option paper signals")
    parser.add_argument("--market", choices=["nse_equity", "us_equity", "nse_options", "us_options", "both", "all"], default="all")
    parser.add_argument("--slot", choices=["plan", "check", "close"], default="plan")
    parser.add_argument("--capital", type=float, default=100000)
    parser.add_argument("--risk-pct", type=float, default=0.0085)
    parser.add_argument("--strategy", choices=list(STRATEGIES.keys()), default="momentum")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, default=Path("public"))
    args = parser.parse_args()

    if args.market == "both":
        markets = ["nse_equity", "us_equity"]
    elif args.market == "all":
        markets = ["nse_equity", "us_equity", "nse_options", "us_options"]
    else:
        markets = [args.market]

    # Validate policy
    policy = load_policy(Path(__file__).resolve().parents[1] / "config" / "policy.toml")
    ok, reasons = validate_policy(policy)
    if not ok:
        print(f"Policy validation failed: {reasons}", file=sys.stderr)
        sys.exit(1)

    for market in markets:
        print(f"\n{'='*50}")
        print(f"Processing {market} ({args.slot})")
        print(f"{'='*50}")

        config = MARKET_CONFIG[market]
        if config.get("kind") == "options":
            signals = build_options_placeholder(market, slot=args.slot)
            args.output_dir.mkdir(parents=True, exist_ok=True)
            out_path = args.output_dir / f"signals.{market}.json"
            out_path.write_text(json.dumps(signals, indent=2))
            print(f"  -> options placeholder: {out_path}")
            continue
        data = load_market_data(market, args.data_dir)

        if not data:
            print(f"No data found for {market}", file=sys.stderr)
            empty_signals = build_unavailable_json(market, args.slot, config, "no_data")
            args.output_dir.mkdir(parents=True, exist_ok=True)
            (args.output_dir / f"signals.{market}.json").write_text(json.dumps(empty_signals, indent=2))
            continue

        # Use primary symbol (index/ETF)
        primary_symbol = config["yahoo_symbol"]
        if primary_symbol not in data:
            # Fallback to first available
            primary_symbol = list(data.keys())[0]

        df = data[primary_symbol]
        print(f"Primary symbol: {primary_symbol}, bars: {len(df)}")

        conditions_path = Path(__file__).resolve().parents[1] / "config" / "conditions.toml"
        with conditions_path.open("rb") as f:
            conditions = tomllib.load(f)

        # Compute features
        features_dict = compute_features_for_symbol(df, primary_symbol, config, conditions)
        if "error" in features_dict:
            print(f"Feature computation failed: {features_dict['error']}", file=sys.stderr)
            fail_closed = build_unavailable_json(
                market, args.slot, config, "insufficient_history", ["ohlcv_history"]
            )
            args.output_dir.mkdir(parents=True, exist_ok=True)
            (args.output_dir / f"signals.{market}.json").write_text(json.dumps(fail_closed, indent=2))
            continue

        print(f"Features: close={features_dict.get('close'):.2f}, trend={features_dict.get('trend')}, "
              f"rsi={features_dict.get('rsi'):.1f}, "
              f"flux={features_dict.get('flux', {}).get('direction')}")

        # flux_direction already added by compute_features_for_symbol

        # Run gates
        gate_passed, gate_result = run_gates(features_dict, config)
        print(f"Gate: {'PASSED' if gate_passed else 'FAILED'} - {gate_result}")

        # Select trade if gate passed
        trade = None
        if gate_passed:
            trade = select_equity_trade(
                features_dict, config, args.strategy, args.capital, args.risk_pct
            )
            if trade:
                print(f"Trade: {trade['symbol']} @ {trade['entry']:.2f} "
                      f"SL:{trade['stop']:.2f} TP:{trade['target']:.2f} "
                      f"Qty:{trade['quantity']} R:R={trade['reward_risk']:.2f}")
            else:
                print("No valid trade after sizing")
                gate_passed = False
                gate_result = {"refused": "sizing_failed", "detail": "Position size < 1"}

        # Build equity state for dashboard
        equity_state = {
            "state": "paper_signal" if trade else "no_trade",
            "decision": "bullish" if trade else "no_trade",
            "entry": trade["entry"] if trade else None,
            "stop": trade["stop"] if trade else None,
            "target": trade["target"] if trade else None,
            "reward_to_risk": trade["reward_risk"] if trade else None,
            "basis": f"{args.strategy} strategy",
            "signals": [{
                "symbol": trade["symbol"],
                "setup": trade["strategy"],
                "side": trade["side"],
                "entry": round(trade["entry"], 4),
                "stop": round(trade["stop"], 4),
                "target": round(trade["target"], 4),
                "quantity": trade["quantity"],
                "notional_inr": round(trade["position_value"], 2),
                "planned_loss_inr": round(trade["max_loss"], 2),
                "net_reward_risk": round(trade["reward_risk"], 2),
            }] if trade else [],
            "available": {},
            "missing_fields": [],
            "reason": gate_result.get("refused") if not trade else None,
        } if trade else {
            "state": "no_trade",
            "reason": gate_result.get("refused", "No setup"),
            "missing_fields": [],
            "available": {},
        }

        # Build and write signals.json
        signals = build_signals_json(
            market, args.slot, features_dict, gate_result, trade, config, equity_state
        )

        args.output_dir.mkdir(parents=True, exist_ok=True)
        output_path = args.output_dir / f"signals.{market}.json"
        output_path.write_text(json.dumps(signals, indent=2))
        print(f"Written: {output_path}")
        if market == ("nse_equity" if "nse_equity" in markets else markets[0]):
            (args.output_dir / "signals.json").write_text(json.dumps(signals, indent=2))
            print(f"Written: {args.output_dir / 'signals.json'}")

    # manifest for static hosting/debug
    manifest = {"generated_at": datetime.now(timezone.utc).isoformat(), "markets": markets, "slot": args.slot}
    (args.output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    print("\n✅ Signal computation complete")


if __name__ == "__main__":
    main()