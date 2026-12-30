#!/usr/bin/env python3
"""Cloud-only options paper signals — no login, no Oracle, no broker session.

NSE lane : the genuine daily NIFTY chain from the NSE public F&O archive
           (UDiFF bhavcopy) plus Yahoo ^NSEI daily bars for the flux gate.
           The decision path is the same one the Oracle daily job runs:
           build_session -> gates -> contract.select_contract.
US lane  : the Yahoo SPY option chain (v7 options endpoint, cookie + crumb)
           plus Yahoo SPY daily bars for the same flux gate. US sizing uses
           declared assumptions (flat fee per round trip, R-multiple target)
           that are surfaced in the output's evidence block. The gate is
           still the only entry gate; nothing here invents a setup.

Every failure mode fails closed to NO_TRADE with a reason: a missing chain,
missing history, a refused gate or an unaffordable contract all publish an
explicit card, never a synthesised trade.
"""

from __future__ import annotations

import argparse
import asyncio
import http.cookiejar
import json
import re
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fno import contract, features, flux, gates, nse, trading  # noqa: E402
from fno.backtest import nifty_call_candidates  # noqa: E402
from fno.datasources.nse_public_archive import NSEPublicArchiveSource  # noqa: E402
from fno.datasources.yahoo import YahooIndexSource  # noqa: E402
from fno.session import build_session  # noqa: E402

MIN_INDEX_BARS = 60  # indicator warm-up, same constant as the daily job
US_CONTRACT_SIZE = 100  # Yahoo "REGULAR" option contract multiplier
US_FEE_PER_ROUND_TRIP_USD = 1.30  # declared: $0.65 per contract per order x 2
US_TARGET_R = 2.0  # declared: matches STRATEGIES["momentum"] target_r_multiple
USER_AGENT = "fno-research/1.0 (public options paper signals)"

SLOT_INFO = {
    "nse_options": {
        "plan": ("09:00", "Session Plan"),
        "check": ("12:00", "Mid-Session"),
        "close": ("15:30", "Market Close"),
    },
    "us_options": {
        "plan": ("14:30", "Session Plan"),
        "check": ("17:00", "Mid-Session"),
        "close": ("21:00", "Market Close"),
    },
}


def load_conditions() -> dict[str, Any]:
    with (ROOT / "config" / "conditions.toml").open("rb") as fh:
        return tomllib.load(fh)


def load_trading() -> dict[str, Any]:
    with (ROOT / "config" / "trading.toml").open("rb") as fh:
        return tomllib.load(fh)


def gate_conditions_for(conditions: dict[str, Any], computed: dict[str, Any]) -> dict[str, Any]:
    """Only require volume_ratio when the feed actually reports usable volume.

    Yahoo index feeds often report zero volume; a missing reading must not be
    laundered into a gate pass or a fabricated 1.0. Same rule as the equity lane.
    """
    cond = dict(conditions)
    required = [name for name in cond.get("required_features", []) if name != "volume_ratio"]
    vol = computed.get("volume_ratio")
    if vol is not None and float(vol) > 0:
        required = required + ["volume_ratio"]
        cond["volume_ratio_min"] = 0.5
    cond["required_features"] = required
    return cond


# ---------------------------------------------------------------- data fetching

async def _daily_candles(symbol: str, lookback_days: int):
    source = YahooIndexSource()
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=lookback_days)
    candles = await source.get_index_candles(symbol=symbol, start=start, end=end, resolution="1d")
    return [
        {"date": c.date.isoformat(), "open": c.open, "high": c.high,
         "low": c.low, "close": c.close, "volume": c.volume}
        for c in candles
    ]


def fetch_daily_bars(symbol: str, lookback_days: int = 220) -> list[dict[str, Any]]:
    try:
        return asyncio.run(_daily_candles(symbol, lookback_days))
    except Exception as exc:  # noqa: BLE001 - fail closed, reason surfaces in the card
        print(f"Warning: daily bars fetch failed for {symbol}: {exc}", file=sys.stderr)
        return []


def latest_archive_chain(lookback_days: int = 10) -> tuple[date | None, dict[str, Any] | None]:
    """The most recent genuinely published session chain, or (None, None).

    The archive publishes after the session closes, so "today" is usually a
    404. Walking back a few sessions finds the newest real chain; the signal
    is labelled with that chain's own date, never with today's.
    """
    source = NSEPublicArchiveSource()
    today = datetime.now(timezone.utc).date()
    for offset in range(lookback_days):
        day = today - timedelta(days=offset)
        try:
            record = source.fetch_chain(day)
        except Exception as exc:  # noqa: BLE001
            print(f"Warning: chain fetch failed for {day}: {exc}", file=sys.stderr)
            continue
        if record.get("status") == "ok" and record.get("row_count", 0) > 0:
            return day, record
    return None, None


def _http_open(opener, url: str, timeout: int = 30):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    return opener.open(request, timeout=timeout)


_CBOE_URL = "https://cdn.cboe.com/api/global/delayed_quotes/options/{symbol}.json"
_CBOE_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.cboe.com/",
}
_OCC_SUFFIX = re.compile(r"^(\d{6})([CP])(\d{8})$")


def cboe_call_rows(symbol: str = "SPY") -> list[dict[str, Any]] | None:
    """CBOE delayed option quotes parsed into raw chain rows. No crumb, no login.

    Returns None only when the feed itself is unreachable; an empty or stale
    chain is a data condition the caller fails closed on, not an error here.
    """
    url = _CBOE_URL.format(symbol=urllib.parse.quote(symbol))
    try:
        request = urllib.request.Request(url, headers=_CBOE_HEADERS)
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except Exception as exc:  # noqa: BLE001
        print(f"Warning: CBOE fetch failed for {symbol}: {exc}", file=sys.stderr)
        return None
    rows: list[dict[str, Any]] = []
    for item in (payload.get("data") or {}).get("options") or []:
        symbol_text = str(item.get("option") or "")
        match = _OCC_SUFFIX.match(symbol_text[-15:])
        if not match:
            continue
        try:
            expiry = datetime.strptime(match.group(1), "%y%m%d").date()
            strike = int(match.group(3)) / 1000.0
        except ValueError:
            continue
        rows.append({
            "expiry": expiry,
            "strike": strike,
            "right": "CE" if match.group(2) == "C" else "PE",
            "bid": float(item.get("bid") or 0.0),
            "ask": float(item.get("ask") or 0.0),
            "volume": int(item.get("volume") or 0),
            "open_interest": int(item.get("open_interest") or 0),
            "last": float(item.get("last_trade_price") or 0.0),
        })
    return rows


def cboe_call_candidates(
    rows: list[dict[str, Any]],
    day: date,
    dte_min: int,
    dte_max: int,
    min_volume: int,
) -> list[dict[str, Any]]:
    """Liquid in-window calls from parsed CBOE rows, in the shared candidate shape."""
    candidates: list[dict[str, Any]] = []
    for row in rows:
        if row["right"] != "CE":
            continue
        if row["bid"] <= 0 or row["ask"] <= 0 or row["bid"] > row["ask"]:
            continue
        if row["volume"] < min_volume:
            continue
        dte = (row["expiry"] - day).days
        if not (dte_min <= dte <= dte_max):
            continue
        candidates.append({
            "expiry": row["expiry"].isoformat(),
            "strike": row["strike"],
            "right": "CE",
            "dte": dte,
            "volume": row["volume"],
            "bid": row["bid"],
            "ask": row["ask"],
            "close": row["last"] or round((row["bid"] + row["ask"]) / 2, 2),
        })
    return candidates


def us_option_chain(symbol: str = "SPY") -> dict[str, Any] | None:
    """One live Yahoo option chain via the cookie+crumb flow. No credentials.

    Yahoo rate-limits per IP; two attempts with a short pause and a query1
    fallback keep a transient 429 from silently emptying the lane. A second
    failure still fails closed as `option_chain_unavailable`.
    """
    import time

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    try:
        _http_open(opener, "https://fc.yahoo.com", timeout=15)
    except Exception:  # noqa: BLE001 - a 404 here still sets the cookie Yahoo wants
        pass

    crumb = None
    for attempt in range(2):
        for host in ("query2.finance.yahoo.com", "query1.finance.yahoo.com"):
            try:
                crumb = _http_open(
                    opener, f"https://{host}/v1/test/getcrumb", timeout=15,
                ).read().decode().strip()
                if crumb and not crumb.startswith("<"):
                    break
            except Exception:  # noqa: BLE001
                crumb = None
            continue
        if crumb and not crumb.startswith("<"):
            break
        if attempt == 0:
            time.sleep(4)
    if not crumb or crumb.startswith("<"):
        print("Warning: Yahoo crumb unavailable after retries", file=sys.stderr)
        return None

    url = (
        "https://query2.finance.yahoo.com/v7/finance/options/"
        f"{urllib.parse.quote(symbol)}?crumb={urllib.parse.quote(crumb)}"
    )
    try:
        with _http_open(opener, url, timeout=30) as response:
            data = json.load(response)
    except Exception as exc:  # noqa: BLE001
        print(f"Warning: Yahoo options fetch failed for {symbol}: {exc}", file=sys.stderr)
        return None
    results = (data.get("optionChain") or {}).get("result") or []
    return results[0] if results else None


# ---------------------------------------------------------------- pure selectors

def us_call_candidates(
    opt_result: dict[str, Any],
    day: date,
    dte_min: int,
    dte_max: int,
    min_volume: int,
) -> list[dict[str, Any]]:
    """Liquid in-window SPY calls in the shape select_contract-style sizing reads.

    Real bid/ask/volume from the chain; strikes with no two-sided quote or no
    volume are dropped rather than given a synthesised price.
    """
    options = opt_result.get("options") or []
    if not options:
        return []
    chain = options[0]
    candidates: list[dict[str, Any]] = []
    for call in chain.get("calls") or []:
        try:
            expiry = datetime.fromtimestamp(call["expiration"], tz=timezone.utc).date()
            strike = float(call["strike"])
            bid = float(call.get("bid") or 0.0)
            ask = float(call.get("ask") or 0.0)
            volume = int(call.get("volume") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if bid <= 0 or ask <= 0 or bid > ask:
            continue
        if volume < min_volume:
            continue
        dte = (expiry - day).days
        if not (dte_min <= dte <= dte_max):
            continue
        last = call.get("lastPrice")
        candidates.append({
            "expiry": expiry.isoformat(),
            "strike": strike,
            "right": "CE",
            "dte": dte,
            "volume": volume,
            "bid": bid,
            "ask": ask,
            "close": float(last) if last else round((bid + ask) / 2, 2),
        })
    return candidates


def us_select(
    candidates: list[dict[str, Any]],
    risk_usd: float,
    capital_usd: float,
    stop_pct: float,
) -> dict[str, Any] | None:
    """Size and price one long call inside the risk budget, or None.

    Mirrors contract.py's documented reasoning (highest affordable premium
    wins; nearest expiry breaks ties) with US dollar arithmetic: the fee per
    contract is inside the sizing denominator, so max loss can never exceed
    the declared risk budget.
    """
    if risk_usd <= 0:
        return None
    affordable = []
    for candidate in candidates:
        ask = candidate["ask"]
        per_contract_cost = ask * US_CONTRACT_SIZE + US_FEE_PER_ROUND_TRIP_USD
        qty = min(
            int(risk_usd // per_contract_cost),
            int(capital_usd // (ask * US_CONTRACT_SIZE)),
        )
        if qty < 1:
            continue
        entry = ask
        stop_premium = entry * (1 - stop_pct)
        target_premium = entry + US_TARGET_R * (entry - stop_premium)
        fees = US_FEE_PER_ROUND_TRIP_USD * qty
        max_loss = entry * US_CONTRACT_SIZE * qty + fees
        net_target = (target_premium - entry) * US_CONTRACT_SIZE * qty - fees
        if max_loss > risk_usd or net_target <= 0:
            continue
        affordable.append({
            **candidate,
            "lot": qty,
            "entry_fill": entry,
            "stop_premium": stop_premium,
            "target_premium": target_premium,
            "max_loss_inr": round(max_loss, 2),  # USD amount; currency is on the card
            "net_target_inr": round(net_target, 2),
            "contract": f"{candidate['expiry']} {candidate['strike']} CE",
        })
    if not affordable:
        return None
    return max(affordable, key=lambda row: (row["entry_fill"], -row["dte"]))


def nifty_lot(day: date, trading_config: dict[str, Any]) -> int:
    """The configured NIFTY lot for `day` (no Oracle timeline in the cloud lane)."""
    cutover = date.fromisoformat(str(trading.require(trading_config, "execution.lot_fallback_cutover")))
    key = "execution.lot_fallback_nifty" if day >= cutover else "execution.lot_fallback_before"
    return int(trading.require(trading_config, key))


# ---------------------------------------------------------------- card building

def _update(
    market: str,
    slot: str,
    chosen: dict[str, Any] | None,
    reason: str | None,
    chain_day: date | None,
    instrument: str,
    time_stop: str,
) -> dict[str, Any]:
    slot_label, title = SLOT_INFO[market].get(slot, SLOT_INFO[market]["plan"])
    published = chosen is not None or reason is not None
    if chosen is not None:
        decision = "bullish"
        label = f"{instrument} call paper signal"
        no_trade_reason = None
        reasons = [f"Chain date {chain_day}", "flux_direction gate passed", "selector sized inside the risk budget"]
        risk_flags: list[str] = []
        gate = [
            {"rule": "flux_direction", "pass": True, "detail": "bullish flux confirmed"},
            {"rule": "selector", "pass": True, "detail": chosen["contract"]},
        ]
    else:
        decision = "no_trade"
        unavailable = reason in {"option_chain_unavailable", "insufficient_history", "no_data"}
        label = "Options unavailable" if unavailable else "No Trade"
        no_trade_reason = reason
        reasons = [reason or "no_setup"]
        risk_flags = ["data_unavailable"] if unavailable else []
        gate = [{"rule": reason or "unknown", "pass": False, "detail": "fail closed"}]
    return {
        "slot": slot_label,
        "title": title,
        "published": published,
        "basis": "Built from the published option chain and the declared flux gate",
        "decision": decision,
        "label": label,
        "champion": "rules",
        "model_confidence": {"baseline": None, "laya": None, "jev": None},
        "change_since_prev": None,
        "indicators": [],
        "reasons": reasons,
        "risk_flags": risk_flags,
        "gate": gate,
        "contract": ({
            "expiry": chosen["expiry"],
            "strike": chosen["strike"],
            "type": chosen.get("right", "CE"),
            "entry": round(chosen["entry_fill"], 4),
            "stop": round(chosen["stop_premium"], 4),
            "target": round(chosen["target_premium"], 4),
            "time_stop": time_stop,
            "lots": chosen["lot"],
            "max_loss_inr": chosen["max_loss_inr"],
        } if chosen else None),
        "no_trade_reason": no_trade_reason,
        "flux": None,
    }


def _signal(
    market: str,
    slot: str,
    chosen: dict[str, Any] | None,
    reason: str | None,
    chain_day: date | None,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    names = {
        "nse_options": ("NIFTY", "Nifty Options (paper)", "INR", "15:15"),
        "us_options": ("SPY", "US Options (paper)", "USD", "16:00"),
    }
    instrument, name, currency, time_stop = names[market]
    now = datetime.now(timezone.utc)
    day_str = (chain_day or now.date()).isoformat()
    return {
        "generated_at": now.isoformat(),
        "market": market,
        "kind": "options",
        "instrument": instrument,
        "name": name,
        "currency": currency,
        "days": [{
            "date": day_str,
            "session_move_pct": None,
            "updates": [_update(market, slot, chosen, reason, chain_day, instrument, time_stop)],
        }],
        "equity_intraday": {
            "state": "not_applicable", "mode": "paper", "reason": "options_lane",
            "missing_fields": [], "available": {}, "signals": [], "metrics": {},
            "date": day_str, "generated_at": now.isoformat(),
        },
        "evidence": {"options_lane": {
            "state": "paper_signal" if chosen else "no_trade",
            "chain_date": chain_day.isoformat() if chain_day else None,
            "paper_only": True,
            **evidence,
        }},
    }


# ---------------------------------------------------------------- lane runners

def nse_options_signal(slot: str, capital: float, risk_pct: float) -> dict[str, Any]:
    conditions = load_conditions()
    trading_config = load_trading()
    chain_day, record = latest_archive_chain()
    if record is None:
        return _signal("nse_options", slot, None, "option_chain_unavailable", None,
                       {"source": "nse_public_archive"})
    rows = record["rows"]
    bars = fetch_daily_bars("^NSEI")
    if len(bars) < MIN_INDEX_BARS:
        return _signal("nse_options", slot, None, "insufficient_history", chain_day,
                       {"source": "nse_public_archive", "chain_rows": record["row_count"]})
    built = build_session(
        chain_day, index_bars=bars, rows=rows, conditions=conditions, index_changes=None,
    )
    computed = built["features"]
    try:
        gates.evaluate_or_raise(
            computed, gate_conditions_for(conditions, computed), trades_taken_today=0,
        )
    except gates.NoTrade as refusal:
        return _signal("nse_options", slot, None, refusal.reason, chain_day,
                       {"source": "nse_public_archive", "chain_rows": record["row_count"],
                        "gate_detail": refusal.detail})
    chain = built["chain"]
    if not chain:
        return _signal("nse_options", slot, None, "no_call_candidates", chain_day,
                       {"source": "nse_public_archive", "chain_rows": record["row_count"]})
    lot = nifty_lot(chain_day, trading_config)
    risk_inr = capital * risk_pct
    try:
        chosen = contract.select_contract(
            chain,
            lot=lot,
            risk_inr=risk_inr,
            slippage=float(trading.require(trading_config, "execution.slippage_inr")),
            target_inr=float(trading.require(trading_config, "execution.target_inr")),
            stop_pct=float(trading.require(trading_config, "execution.stop_pct")),
            min_volume=nse.LOT_MIN_VOLUME,
        )
    except contract.NoViableContract as refusal:
        return _signal("nse_options", slot, None, "no_viable_contract", chain_day,
                       {"source": "nse_public_archive", "chain_rows": record["row_count"],
                        "selector_rejections": refusal.reasons})
    flux_reading = computed.get("flux") or flux.compute_flux(computed, conditions)
    signal = _signal("nse_options", slot, chosen, None, chain_day, {
        "source": "nse_public_archive",
        "chain_rows": record["row_count"],
        "lot": chosen["lot"],
        "flux_direction": flux_reading.get("direction"),
        "momentum_score": flux_reading.get("momentum_score"),
    })
    signal["days"][0]["updates"][0]["flux"] = flux_reading
    return signal


def us_options_signal(slot: str, capital: float, risk_pct: float) -> dict[str, Any]:
    conditions = load_conditions()
    trading_config = load_trading()
    day = datetime.now(timezone.utc).date()
    dte_min = int(trading.require(trading_config, "execution.dte_min"))
    dte_max = int(trading.require(trading_config, "execution.dte_max"))
    min_volume = int(trading.require(trading_config, "execution.min_volume"))

    # CBOE delayed quotes are the primary no-login source; Yahoo's crumb-gated
    # endpoint is the fallback. Both failing fails closed, never synthesises.
    source = "cboe_delayed_quotes"
    cboe_rows = cboe_call_rows("SPY")
    if cboe_rows is not None:
        candidates = cboe_call_candidates(cboe_rows, day, dte_min, dte_max, min_volume)
    else:
        source = "yahoo_options"
        opt = us_option_chain("SPY")
        if not opt:
            return _signal("us_options", slot, None, "option_chain_unavailable", None,
                           {"source": source})
        candidates = us_call_candidates(opt, day, dte_min, dte_max, min_volume)
    bars = fetch_daily_bars("SPY")
    if len(bars) < MIN_INDEX_BARS:
        return _signal("us_options", slot, None, "insufficient_history", day,
                       {"source": source, "candidates": len(candidates)})
    computed = features.compute(bars, index_changes=None, option_rows=None, day=day)
    computed["flux"] = flux.compute_flux(computed, conditions)
    computed["flux_direction"] = computed["flux"].get("direction")
    if candidates:
        computed["dte"] = min(candidate["dte"] for candidate in candidates)
    try:
        gates.evaluate_or_raise(
            computed, gate_conditions_for(conditions, computed), trades_taken_today=0,
        )
    except gates.NoTrade as refusal:
        return _signal("us_options", slot, None, refusal.reason, day,
                       {"source": source, "candidates": len(candidates),
                        "gate_detail": refusal.detail})
    if not candidates:
        return _signal("us_options", slot, None, "no_liquid_candidates", day,
                       {"source": source,
                        "dte_window": [dte_min, dte_max], "min_volume": min_volume})
    chosen = us_select(candidates, capital * risk_pct, capital,
                       float(trading.require(trading_config, "execution.stop_pct")))
    if chosen is None:
        return _signal("us_options", slot, None, "no_affordable_contract", day,
                       {"source": source, "candidates": len(candidates)})
    signal = _signal("us_options", slot, chosen, None, day, {
        "source": source,
        "candidates": len(candidates),
        "contract_size": US_CONTRACT_SIZE,
        "fee_per_round_trip_usd": US_FEE_PER_ROUND_TRIP_USD,
        "target_r": US_TARGET_R,
        "flux_direction": computed["flux"].get("direction"),
        "momentum_score": computed["flux"].get("momentum_score"),
    })
    signal["days"][0]["updates"][0]["flux"] = computed["flux"]
    return signal


def compute_options_signal(market: str, slot: str = "plan", capital: float = 100000.0,
                           risk_pct: float = 0.0085) -> dict[str, Any]:
    if market == "nse_options":
        return nse_options_signal(slot, capital, risk_pct)
    if market == "us_options":
        return us_options_signal(slot, capital, risk_pct)
    raise ValueError(f"unknown options market: {market}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compute cloud options paper signals")
    parser.add_argument("--market", choices=["nse_options", "us_options", "both", "all"], default="all")
    parser.add_argument("--slot", choices=["plan", "check", "close"], default="plan")
    parser.add_argument("--capital", type=float, default=100000)
    parser.add_argument("--risk-pct", type=float, default=0.0085)
    parser.add_argument("--output-dir", type=Path, default=Path("public"))
    args = parser.parse_args(argv)

    markets = {"both": ["nse_options", "us_options"], "all": ["nse_options", "us_options"]}.get(
        args.market, [args.market]
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for market in markets:
        print(f"\n{'=' * 50}\nProcessing {market} ({args.slot})\n{'=' * 50}")
        signal = compute_options_signal(market, slot=args.slot, capital=args.capital,
                                        risk_pct=args.risk_pct)
        out_path = args.output_dir / f"signals.{market}.json"
        out_path.write_text(json.dumps(signal, indent=2))
        update = signal["days"][0]["updates"][0]
        print(f"  -> {update['decision']}: {update.get('no_trade_reason') or (update.get('contract') or {}).get('contract', 'signal')}")
        print(f"  -> wrote {out_path}")
    print("\n✅ Options signal computation complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
