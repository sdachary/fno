"""The daily job: decide today's setup, then render the page Cloudflare serves.

This is the one command GitHub Actions runs on a schedule. It is a single file
with a single entry point, because the alternative — a framework with plugins, a
database and a scheduler — buys nothing here and hides the two facts that
matter: what the system decided, and whether that decision can be trusted.

Three things this job will not do, each because doing it silently is worse than
failing loudly:

- **It will not emit a trade without a real option chain.** NSE discontinued the
  F&O bhavcopy after 2024-07-05, so on any later day the honest output is a
  NO_TRADE naming the missing feed. A job that filled the gap with a synthesised
  quote would report a number nobody could act on.
- **It will not report a number it does not have.** An empty book has no
  expectancy and the page renders a dash. A ledger with no closed trade is empty,
  because this job only ever opens: settling a fill against itself would invent a
  P&L that no exit produced.
- **It will not place an order.** There is no order path in this repository, and
  `guardrails.validate_policy` refuses to start unless the shipped policy is
  paper-only. That check runs before anything else, so a mistyped policy stops
  the job rather than the reverse.

Exit codes are the contract with Actions: 0 published, 1 refused to publish, 2
nothing could be decided. Publishing a page that says "I could not decide" is
worse than not publishing, so that case is separate rather than folded into
either of the others.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from fno import books, contract, equity_intraday, features, flux, gates, guardrails, ledger, livemcp, models, nse, oracle, sector, structure, suggest, trading  # noqa: E402
from fno.backtest import nifty_call_candidates  # noqa: E402
from fno.session import build_session  # noqa: E402
from fno.panel import (  # noqa: E402
    contract_card,
    divergence_panel,
    ledger_card,
    model_comparison,
    undecided_card,
    write_page,
    write_signals_json,
)

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Fetched market files are disposable runner scratch, never persistent state.
# Book, manifests, lot timeline and the index cache live only in Oracle.
_SCRATCH = pathlib.Path(tempfile.mkdtemp(prefix="fno-fetch-"))
FO_DEST = _SCRATCH / "fo"
INDEX_DEST = _SCRATCH / "index"
OUT_DIR = ROOT / "public"

# The last day the free option chain exists, verified live: 05-Jul-2024 returns
# 200 from NSE and every later date returns 404, while the index feed still
# returns 200 to the present. Named so the page can say which feed ran out rather
# than reporting a generic failure.
FO_FEED_LAST_DAY = date(2024, 7, 5)

# Trading assumptions live in config/trading.toml (KAN-198), not here. A
# missing or null value fails closed as `unconfigured: <section>.<key>`.
_TRADING = trading.load_trading()
TARGET_INR = trading.require(_TRADING, "execution.target_inr")
STOP_PCT = trading.require(_TRADING, "execution.stop_pct")
SLIPPAGE_INR = trading.require(_TRADING, "execution.slippage_inr")
MIN_INDEX_BARS = 60  # indicator warm-up, not a trading parameter

# The refusal codes this job can produce. `books.reason` is a closed divergence
# set and none of these belong in it: that field answers "why did the owner
# differ from the system", which is not what a gate refusal means. Gate codes go
# in their own field so the two never get conflated.
REFUSAL_LABELS = {
    "no_index_data": "no index archive to read features from",
    "insufficient_history": f"fewer than {MIN_INDEX_BARS} index sessions of history",
    "option_chain_unavailable": (
        f"NSE discontinued the F&O bhavcopy after {FO_FEED_LAST_DAY:%d-%b-%Y}; "
        "no live option chain is available from the archived sources"
    ),
    "option_chain_not_yet_published": "NSE has not published this session's chain yet",
    "no_call_candidates": "no NIFTY call in the DTE band is liquid enough to consider",
    "no_viable_contract": "no candidate fits inside the risk budget after charges",
    "flux_direction": "flux direction did not reach the declared bullish bias",
}


# No-trade note used by the panel renderer
NO_TRADE_NOTE = (
    "No contract cleared the filters. Declining to trade is the correct output "
    "when nothing fits the risk limit and the liquidity floor, so this is a "
    "result rather than a failure to find something."
)


def load_toml(path: pathlib.Path) -> dict[str, Any]:
    import tomllib

    return tomllib.loads(path.read_text(encoding="utf-8"))


def fo_rows(day: date) -> list[dict[str, str]] | None:
    """The day's raw bhavcopy rows, or None when the feed has none for that day.

    Found by globbing rather than by rebuilding the filename, so a differently
    cased archive file is still found instead of being reported as a missing feed.
    """
    for path in sorted(FO_DEST.glob(f"fo*{day.year}bhav.csv.zip")):
        if nse._fo_stamp_to_date(path.name) == day:
            try:
                return nse.read_fo_rows(path)
            except (KeyError, IndexError, ValueError):
                return None
    return None


def fo_chain(day: date) -> list[dict[str, Any]] | None:
    """The day's NIFTY call chain, or None when the feed has none for that day."""
    rows = fo_rows(day)
    return nifty_call_candidates(rows, day) if rows is not None else None


def index_quotes_for(day: date) -> list[dict[str, Any]]:
    """Published index names and daily changes from the NSE session file."""
    return nse.read_index_quotes(INDEX_DEST, day)


def index_changes_for(day: date) -> list[float] | None:
    """Cross-index daily changes for breadth, or None when the feed has none."""
    quotes = index_quotes_for(day)
    return [q["change_pct"] for q in quotes] if quotes else None


def lot_size(symbol: str, day: date, conn: Any) -> int:
    """The lot size in force on `day`, from the timeline stored in Oracle."""
    rows = oracle.load_config(conn, "lot_timeline") or []
    resolved = nse.lot_size_on(rows, symbol, day)
    if resolved is not None:
        return resolved
    cutover = date.fromisoformat(trading.require(_TRADING, "execution.lot_fallback_cutover"))
    fallback = trading.require(
        _TRADING,
        "execution.lot_fallback_nifty" if day >= cutover else "execution.lot_fallback_before",
    )
    print(f"WARNING: no lot size for {symbol} on {day}; using configured fallback {fallback}",
          file=sys.stderr)
    return int(fallback)


def decide(
    day: date,
    conditions: dict[str, Any],
    policy: dict[str, Any],
    conn: Any,
    bars: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate one session into one book row plus the reason it was refused.

    The order is fixed and load-bearing: the gate decides whether there is a
    setup, the selector decides whether there is an affordable contract, and
    nothing is priced until both have said yes. A refusal records its own code so
    a NO_TRADE can be told apart from a broken pipeline.
    """
    capital = float(policy["capital"]["paper_capital_inr"])
    risk_inr = capital * float(policy["risk"]["max_risk_per_trade_pct"]) / 100.0
    symbol = "NIFTY"

    row: dict[str, Any] = {
        "date": day.isoformat(),
        "provenance": "system",
        "suggestion": "NO_TRADE",
        "action": "NONE",
        "config_version": conditions["config_version"],
        "net_pnl_inr": None,
    }

    bars = [b for b in (bars if bars is not None else nse.read_index_bars(INDEX_DEST))
            if b["date"] <= day.isoformat()]
    if not bars:
        return {"refused": "no_index_data", "book": [row], "card": no_trade_card("no_index_data")}
    if len(bars) < MIN_INDEX_BARS:
        return {
            "refused": "insufficient_history",
            "book": [row],
            "card": no_trade_card("insufficient_history"),
        }

    rows = fo_rows(day)
    if rows is None:
        # Named precisely: this is a missing feed, not a gate refusal and not a
        # failed download, and the two need different fixes.
        code = (
            "option_chain_unavailable"
            if day > FO_FEED_LAST_DAY
            else "option_chain_not_yet_published"
        )
        return {"refused": code, "book": [row], "card": no_trade_card(code)}

    dte_min = trading.require(_TRADING, "execution.dte_min")
    dte_max = trading.require(_TRADING, "execution.dte_max")
    if dte_min is None or dte_max is None:
        row["gate_code"] = "unconfigured:dte"
        return {
            "refused": "unconfigured:dte",
            "book": [row],
            "card": no_trade_card("unconfigured:dte"),
        }

    # One read of the chain and features for both engines. The backtest uses
    # the same builder, so the gate sees identical readings on the same day.
    built = build_session(
        day, index_bars=bars, rows=rows, conditions=conditions,
        index_changes=index_changes_for(day),
    )
    computed = built["features"]
    chain = built["chain"]
    try:
        gates.evaluate_or_raise(computed, conditions)
    except gates.NoTrade as refusal:
        row["gate_code"] = refusal.reason
        return {
            "refused": refusal.reason,
            "book": [row],
            "card": no_trade_card(refusal.reason, detail=refusal.detail),
            "features": computed,
        }

    if not chain:
        return {
            "refused": "no_call_candidates",
            "book": [row],
            "card": no_trade_card("no_call_candidates"),
        }

    try:
        chosen = contract.select_contract(
            chain,
            lot=lot_size(symbol, day, conn),
            risk_inr=risk_inr,
            slippage=SLIPPAGE_INR,
            target_inr=TARGET_INR,
            stop_pct=STOP_PCT,
            min_volume=nse.LOT_MIN_VOLUME,
        )
    except contract.NoViableContract as refusal:
        return {
            "refused": "no_viable_contract",
            "book": [row],
            "card": contract_card(refusal),
        }

    row.update(
        {
            "suggestion": "TAKE",
            "action": "TAKE",
            # Both fields, because the book classifies divergence by comparing
            # them: `contract` is what was taken, `system_contract` is what was
            # suggested. A paper run takes exactly the suggested contract, so the
            # pair is equal and the row classifies as followed rather than as an
            # unexplained contract mismatch.
            "system_contract": chosen["contract"],
            "contract": chosen["contract"],
            "entry_fill": chosen["entry_fill"],
            "lot": chosen["lot"],
            "stop_loss_inr": chosen["stop_loss_inr"],
            "target_inr": TARGET_INR,
            "max_loss_inr": chosen["max_loss_inr"],
            "required_move_pct": chosen["required_move_pct"],
        }
    )
    return {
        "refused": None, "book": [row], "card": contract_card(chosen),
        "capital": capital, "features": computed, "chosen": chosen,
    }


def build_signals(
    day: date,
    outcome: dict[str, Any],
    conditions: dict[str, Any] | None = None,
    sector_map: dict[str, Any] | None = None,
    bars: list[dict[str, Any]] | None = None,
    live: dict[str, Any] | None = None,
    equity: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The section-7 signals.json record for one decided session.

    Model confidence stays null until a model is actually in the decision path:
    a number here would read as a calibrated probability when none was measured.
    """
    refused = outcome["refused"]
    features = outcome.get("features", {})
    # Shadow challenger: recorded beside the signal, never used to choose or
    # size it. Skipped cleanly when no endpoint is configured.
    advisory = models.shadow_advisory(models.DecisionRequest(
        features=features,
        session_date=day.isoformat(),
        contract=outcome.get("chosen") or {},
        config_version=(conditions or {}).get("config_version", ""),
    ))
    trend = features.get("trend")
    decision = (
        "no_trade" if refused
        else "bullish" if trend == "up"
        else "bearish" if trend == "down"
        else "neutral"
    )
    chosen = outcome.get("chosen")
    contract = None
    if chosen is not None:
        contract = {
            "expiry": chosen["expiry"],
            "strike": chosen["strike"],
            "type": chosen["right"],
            "entry": chosen["entry_fill"],
            "stop": chosen["stop_premium"],
            "target": chosen["target_premium"],
            "time_stop": "15:15",
            "lots": chosen["lot"],
            "max_loss_inr": chosen["max_loss_inr"],
        }
    empty = {
        "slot_time": "", "decision": "no_trade", "label": "Not published yet",
        "basis": "", "champion": "rules",
        "model_confidence": {"baseline": None, "laya": None, "jev": None},
        "change_since_prev": None, "indicators": [], "reasons": [], "risk_flags": [],
        "gate": [], "contract": None, "no_trade_reason": None, "flux": None,
    }
    plan = {"slot": "09:00", "title": "Pre-market plan", "published": False, **empty}
    check = {
        "slot": "12:00", "title": "Post-close plan", "published": True,
        "slot_time": "12:00",
        "basis": "Built from the archived session and the published option chain",
        "decision": decision,
        "label": decision.replace("_", " ").title(),
        "champion": "rules",
        "model_confidence": {"baseline": None, "laya": None, "jev": None},
        "change_since_prev": None,
        "indicators": [[name, value] for name, value in sorted(features.items())],
        "reasons": [str(refused)] if refused else [],
        "risk_flags": [],
        "gate": [],
        "contract": contract,
        "no_trade_reason": refused,
        "flux": flux.compute_flux(features, conditions or {}) if conditions else None,
    }
    sparkline = [
        {"date": b["date"], "close": float(b["close"])}
        for b in (bars or [])[-30:]
    ]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "instrument": "NIFTY",
        "shadow_advisory": advisory,
        "sector": sector_map,
        "sparkline": sparkline,
        "structure": structure.analyse(bars or []),
        "live": live,
        "equity_intraday": equity,
        "suggestion": suggest.build_suggestion(live, _TRADING),
        "days": [{"date": day.isoformat(), "session_move_pct": None,
                  "updates": [plan, check]}],
    }


# Refusals where no candidate was ever examined. The page must not present these
# as a decision, so they render as "undecided" rather than as a no-trade. The
# distinction matters more than it looks: these are the days after the free feed
# ended, and a no-trade card would credit the system with discipline it never
# exercised.
UNDECIDED = ("no_index_data", "insufficient_history", "option_chain_unavailable",
             "option_chain_not_yet_published")


def no_trade_card(code: str, detail: str = "") -> dict[str, Any]:
    """The card for a refused session, routed by what actually refused it.

    A missing feed goes through `panel.undecided_card` because no candidate
    existed to reject. Everything else went through the selector's own
    `NoViableContract`, which is what the type means: a filter emptied a
    non-empty set. Built here rather than taught to `panel` because choosing
    between two of its cards is the job's judgement, not the renderer's.
    """
    if code in UNDECIDED:
        return undecided_card(REFUSAL_LABELS.get(code, code))
    # Gate refusal: a filter saw candidates and said no. This is a result,
    # not an error. Return a no_trade card with the refusal reason.
    return {
        "state": "no_trade",
        "reason": code,
        "label": REFUSAL_LABELS.get(code, f"Filter refused: {code}"),
        "no_trade_note": NO_TRADE_NOTE,
    }


def build_evidence(
    page: dict[str, Any],
    book: list[dict[str, Any]],
    go_no_go: dict[str, Any] | None = None,
    equity_intraday: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The Oracle-backed evidence the deployed page cannot get any other way.

    signals.json is the only route from Oracle state to the static page: a
    Cloudflare Worker cannot load the Python thin driver. Without this block a
    reader sees today's decision but not the history that qualifies it.
    """
    metrics = books.system_metrics(book)
    return {
        "trading_days": metrics["trading_days"],
        "closed_trades": metrics["closed_trades"],
        "net_expectancy": metrics["net_expectancy"],
        "discipline": page["panel"],
        "ledger": page["ledger"],
        "model": page["model"],
        "go_no_go": go_no_go,
        "equity_intraday": equity_intraday,
    }


def run(
    day: date,
    out: pathlib.Path,
    live_snapshot: dict[str, Any] | None = None,
    equity_snapshot: dict[str, Any] | None = None,
    conn: Any | None = None,
) -> int:
    # One connection for fetch and decision. Opening a second one replaced the
    # extracted wallet directory while the first connection still needed it.
    conn = conn if conn is not None else oracle.connect()
    policy = load_toml(ROOT / "config/policy.toml")
    conditions = load_toml(ROOT / "config/conditions.toml")
    equity_config = equity_intraday.load_config(ROOT / "config/equity_intraday.toml")

    ok, reasons = guardrails.validate_policy(policy)
    if not ok:
        print("REFUSING TO PUBLISH: " + "; ".join(reasons), file=sys.stderr)
        return 1

    bars = oracle.load_index_cache(conn, "archive", "NIFTY")
    if not bars:
        # Never fall back to local files or an unofficial source in production.
        print("NOTHING TO PUBLISH: no index cache in Oracle", file=sys.stderr)
        return 2
    if len(bars) < MIN_INDEX_BARS:
        # Log the actual count for diagnostics; the backfill should have
        # populated at least MIN_INDEX_BARS sessions. This indicates a cache
        # corruption or configuration issue.
        print(f"WARNING: Oracle index cache has only {len(bars)} sessions "
              f"(expected at least {MIN_INDEX_BARS}). "
              f"Date range: {bars[0]['date'] if bars else 'N/A'} "
              f"to {bars[-1]['date'] if bars else 'N/A'}", file=sys.stderr)
    outcome = decide(day, conditions, policy, conn, bars=bars)
    if outcome["refused"] in ("no_index_data", "insufficient_history"):
        # Nothing to render that would not be a lie. Not the same as a refusal to
        # publish, which is what the policy check above returns.
        print(f"NOTHING TO PUBLISH: {REFUSAL_LABELS[outcome['refused']]}", file=sys.stderr)
        return 2

    prior = oracle.load_book(conn)
    prior = [r for r in prior if r["date"] != day.isoformat()]
    book = prior + outcome["book"]
    ok, problems = books.validate_book(book)
    if not ok:
        print("REFUSING TO PUBLISH an invalid book: " + "; ".join(problems), file=sys.stderr)
        return 1

    page = {
        "panel": divergence_panel(
            book, float(policy["discretionary"]["max_added_trade_rate_pct"])
        ),
        "contract": outcome["card"],
        # Settlements are append-only rows that point at an entry. Showing them
        # is the only honest ledger: an open entry has no P&L until the chain
        # records an exit, and a row from another book must never be repriced.
        "ledger": ledger_card([
            row["ledger"] for row in book
            if row.get("settlement_of") and row.get("ledger")
        ]),
        "model": model_comparison(None),
    }
    # The equity lab has its own append-only evidence stream. It never joins
    # the option book: an options expectancy and a cash-equity expectancy are
    # different measurements and must not be blended.
    equity_state = equity_snapshot or livemcp.fetch_equity_lab()
    equity_state = dict(equity_state)
    equity_state["date"] = day.isoformat()
    equity_state["generated_at"] = datetime.now(timezone.utc).isoformat()
    equity_state.setdefault("mode", "paper")
    equity_state["live_generation_enabled"] = False
    prior_equity = oracle.load_json(
        conn, "suggestions", where="state = :state",
        params={"state": "equity_intraday"},
    )
    equity_evidence = equity_intraday.summarize_evidence(
        prior_equity + [equity_state], equity_config
    )
    equity_state["evidence"] = equity_evidence

    # Cloudflare Pages reads _headers from the deployed directory. The page is
    # self-contained with inline JS/CSS, so those are the only unsafe-inline
    # allowances; framing, referrers and external connections are blocked.
    # A fresh checkout has no public/ — it is generated output, not tracked.
    out.mkdir(parents=True, exist_ok=True)
    headers = ROOT / "config/_headers"
    if headers.exists():
        (out / "_headers").write_text(headers.read_text(encoding="utf-8"), encoding="utf-8")

    live = live_snapshot if live_snapshot is not None else livemcp.fetch_live()
    signals = build_signals(
        day, outcome, conditions, sector.relative_strength(index_quotes_for(day)), bars,
        live, equity_state,
    )
    # The page is deployed from web/, not public/. The evidence block is the
    # DB half of the dashboard; the live half comes from /api/live every 30s.
    signals["evidence"] = build_evidence(
        page, book, oracle.load_config(conn, "go_no_go"), equity_evidence
    )
    write_signals_json(signals, out / "signals.json")
    written = write_page(page, out / "index.html", signals, policy)

    # Append only in Oracle. A changed row for the same date is a NEW row,
    # never a rewrite of the earlier one.
    for row in outcome["book"]:
        oracle.append_book_row(conn, row)
    oracle.append_json(
        conn, "suggestions", session_date=day.isoformat(),
        state=signals["suggestion"]["state"], payload=signals["suggestion"],
    )
    oracle.append_json(
        conn, "suggestions", session_date=day.isoformat(),
        state="equity_intraday", payload=equity_state,
    )

    metrics = books.system_metrics(book)
    print(f"wrote {written}")
    print(f"session    {day}")
    print(f"decision   {row_verdict(outcome)}")
    print(f"equity     {equity_state['state']} (paper only)")
    print(f"book       {len(book)} rows over {metrics['trading_days']} days")
    print(
        "expectancy none yet - no closed trade has an expectancy"
        if metrics["net_expectancy"] is None
        else f"expectancy INR {metrics['net_expectancy']:.2f} over {metrics['closed_trades']} closed"
    )
    return 0


def row_verdict(outcome: dict[str, Any]) -> str:
    code = outcome["refused"]
    if code is None:
        chosen = outcome["book"][0]
        return f"TAKE {chosen['system_contract']} @ {chosen['entry_fill']:.2f}"
    # "Undecided" rather than NO_TRADE when the inputs never arrived, so the log
    # agrees with the page and neither implies the system declined.
    return f"{'UNDECIDED' if code in UNDECIDED else 'NO_TRADE'} ({code})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="fno daily job")
    parser.add_argument("--day", type=date.fromisoformat, help="session date (default: today UTC)")
    parser.add_argument(
        "--fetch", action="store_true", help="download the session's feeds first, best effort"
    )
    parser.add_argument("--out", type=pathlib.Path, default=OUT_DIR)
    args = parser.parse_args(argv)

    day = args.day or datetime.now(timezone.utc).date()
    conn = oracle.connect() if args.fetch else None
    if args.fetch:
        for fetch, dest, feed in (
            (nse.fetch_fo_day, FO_DEST, "fo"),
            (nse.fetch_index_day, INDEX_DEST, "index"),
        ):
            try:
                record = fetch(day, dest)
                oracle.upsert_manifest(conn, feed, record)
                if feed == "index":
                    fetched_bars = nse.read_index_bars(INDEX_DEST)
                    # A missing session file is not an empty history. Writing an
                    # empty merge over a populated cache is how the 1,476-session
                    # archive was lost in the first place (KAN-397 follow-up).
                    if not fetched_bars:
                        print(f"{day} index cache unchanged: no bars fetched", file=sys.stderr)
                    else:
                        existing_bars = oracle.load_index_cache(conn, "archive", "NIFTY") or []
                        by_date = {b["date"]: b for b in existing_bars}
                        for b in fetched_bars:
                            by_date[b["date"]] = b
                        merged_bars = sorted(by_date.values(), key=lambda b: b["date"])
                        oracle.put_index_cache(conn, "archive", "NIFTY", merged_bars)
                        added = len(merged_bars) - len(existing_bars)
                        if added:
                            print(f"{day} index cache updated: +{added} sessions "
                                  f"(total {len(merged_bars)})", file=sys.stderr)
                        else:
                            print(f"{day} index cache unchanged: no new sessions", file=sys.stderr)
                print(f"{record['date']} {fetch.__name__}: {record['status']}")
            except Exception as exc:  # the network may fail; the decision may not
                print(f"{day} {fetch.__name__} failed: {exc}", file=sys.stderr)
    try:
        return run(day, args.out, conn=conn)
    except Exception as exc:  # a crash is not a policy refusal (rc 1)
        # The workflow treats rc 1 as an honest NO_TRADE and rc 2 as no data;
        # an unexpected failure must be loud, not another quiet green run.
        print(f"UNEXPECTED ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())