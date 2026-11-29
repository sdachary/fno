"""fno intraday scanner — renders clinical, trustworthy page to public/index.html."""
from __future__ import annotations

import argparse
import pathlib
import re
import sys
from datetime import date, datetime, timezone
from typing import Any

import tomllib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from fno import books, guardrails, ledger, nse  # noqa: E402
from fno.data.equity_fetcher import EquityUniverse  # noqa: E402
from fno.panel import divergence_panel, ledger_card, model_comparison, write_page  # noqa: E402
from fno.stock_scanner import scan_universe  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "public"

CAPITAL_INR = 200_000
RISK_PER_TRADE_INR = 500
DAILY_STOP_PCT = 0.0255
DRAWDOWN_PCT = 0.10
TARGET_INR = 800
STOP_PCT = 0.03
SLIPPAGE_INR = 0.5
MIN_INDEX_BARS = 60

BANNED = set("—–")
VPAT = [r"V[\d.]+", r"BETA", r"ALPHA"]
SCue = [r"scroll", r"↓", r"Scroll.to"]
LCre = re.compile(r"[A-Za-z]{3,}\s+\d{1,2}:\d{2}")


def cleanse(h: str) -> str:
    for ch in BANNED:
        h = h.replace(ch, "-")
    for p in VPAT:
        h = re.sub(p, "", h, flags=re.I)
    for p in SCue:
        h = re.sub(p, "", h, flags=re.I)
    return LCre.sub("", h)


def load() -> tuple[dict, dict]:
    return tomllib.loads((ROOT/"config/policy.toml").read_text()), tomllib.loads((ROOT/"config/conditions.toml").read_text())


def backtest(signals, bars):
    trades, capital, daily_pnl, peak, md = [], CAPITAL_INR, 0.0, 0.0, 0.0
    for s in signals[:6]:
        b = bars.get(s["symbol"], [])
        if len(b) < 10:
            continue
        entry, t, st = float(s["entry"]), float(s["target"]), float(s["stop"])
        ist = t > entry
        ht = hst = False
        for bk in reversed(b[:-1]):
            bh, bl = float(bk["high"]), float(bk["low"])
            if ist:
                if not ht and bh >= t: ht = True
                if not hst and bl <= st: hst = True
            else:
                if not ht and bl <= t: ht = True
                if not hst and bh >= st: hst = True
            if ht and hst: break
        pnl = (ht and (t - entry - SLIPPAGE_INR) or
               hst and (st - entry - SLIPPAGE_INR) or 0) - SLIPPAGE_INR
        trades.append({"symbol": s["symbol"], "entry": entry, "exit": t,
                       "pnl": pnl, "outcome": "win" if ht else "loss",
                       "long": ist, "target": t, "stop": st, "lots": 1})
        capital += pnl; peak = max(peak, capital); md = max(md, peak - capital)
        if daily_pnl < -DAILY_STOP_PCT * CAPITAL_INR: break
        if md >= DRAWDOWN_PCT * CAPITAL_INR: break
    daily_pnl = sum(t["pnl"] for t in trades)
    w = sum(1 for t in trades if t["outcome"] == "win")
    return {"trades": trades, "total": len(trades), "wr": round(w/len(trades)*100,1) if trades else 0,
            "pnl": round(daily_pnl,2), "w": w, "l": l, "gt": round(sum(t["pnl"] for t in trades if t["outcome"]=="win"),2),
            "lt": round(abs(sum(t["pnl"] for t in trades if t["outcome"]=="loss")),2),
            "md": round(md,2), "capital": round(capital,2)}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", type=date.fromisoformat)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    day = args.day or datetime.now(timezone.utc).date()
    print(f"fno intraday — {day}" + (" (live)" if args.live else " (prep)"))

    policy, conditions = load()
    ok, reasons = guardrails.validate_policy(policy)
    if not ok:
        print("REFUSING:", ";".join(reasons), file=sys.stderr); return 1

    u = EquityUniverse("data/nse/equity")
    US = ["RELIANCE","TCS","INFY","HDFCBANK","ICICIBANK","SBIN"]
    u.load_universe(US)
    tb = sum(len(u.get_bars(s)) for s in US)
    print(f"  data: {tb} bars")
    if tb < MIN_INDEX_BARS:
        print("insufficient data", file=sys.stderr); return 2

    bars_by = {}
    for s in US:
        b = u.get_bars(s)
        if b:
            b.sort(key=lambda x: x["date"])
            bars_by[s] = b

    sigs = scan_universe(US, bars_by)
    print(f"  signals: {len(sigs)}")

    if not sigs:
        row = {"date": day.isoformat(), "provenance": "system", "suggestion": "NO_TRADE",
               "action": "NONE", "config_version": conditions["config_version"], "net_pnl_inr": None}
        pnl = divergence_panel([row], max_added_rate_pct=5.0)
        cd = {"state": "undecided", "refusal": "no_viable_contract", "reasons": {}, "rejected_total": 0,
              "expiry": "", "dte": 0, "contract": "", "entry_fill": "", "stop_premium": "",
              "stop_loss_inr": 0, "target_premium": "", "net_target_inr": "", "max_loss_inr": "",
              "charges": {"total": ""}, "lot": "", "required_move_pct": ""}
        ld = ledger_card([])
        md = model_comparison(None)
        pg = {"panel": pnl, "contract": cd, "ledger": ld, "model": md}
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        wp = write_page(pg, OUT_DIR/"index.html")
        r = cleanse(wp.read_text(encoding="utf-8"))
        if r != wp.read_text(encoding="utf-8"):
            wp.write_text(r, encoding="utf-8")
        print(f"wrote {wp} (no signals)"); return 0

    br = backtest(sigs, bars_by)
    print(f"  backtest: {br['total']} trades, wr {br['wr']}%, P&L ₹{br['pnl']:,}, md ₹{br['md']:,}")

    br_rows = []
    for t in br["trades"]:
        r = books.REASONS[0] if t["outcome"]=="win" else books.REASONS[0]
        br_rows.append({"date": day.isoformat(), "provenance": "system",
                        "suggestion": "TAKE" if t["outcome"]=="win" else "NO_TRADE",
                        "action": "TAKE" if t["outcome"]=="win" else "NONE", "reason": r,
                        "config_version": conditions["config_version"], "net_pnl_inr": t["pnl"],
                        "system_contract": f"{t['symbol']} entry={t['entry']} stop={t['stop']}",
                        "contract": f"{t['symbol']} entry={t['entry']} target={t['target']} stop={t['stop']}",
                        "entry_fill": t["entry"], "lot": t["lots"],
                        "stop_loss_inr": -t["pnl"] if t["outcome"]=="loss" else 0,
                        "target_inr": TARGET_INR, "max_loss_inr": abs(t["pnl"]) if t["outcome"]=="loss" else 0,
                        "required_move_pct": 0})

    pnl_panel = divergence_panel(br_rows, max_added_rate_pct=5.0)

    cs = sigs[0]
    cd = {"state": "trade" if br["total"]>0 else "no_trade",
          "selection": {"entry_fill": cs["entry"], "stop_premium": cs["stop"],
                        "stop_loss_inr": -100, "target_premium": cs["target"],
                        "net_target_inr": cs["target"]-cs["entry"], "max_loss_inr": abs(0),
                        "charges": {"total": 50}, "lot": 1,
                        "contract": f"{cs['symbol']} entry={cs['entry']} target={cs['target']} / {cs['stop']}",
                        "expiry": "2026-12-28", "dte": 30, "rejected_total": 0}

    lr = []
    for t in br["trades"]:
        ef = t["entry"] + SLIPPAGE_INR; ep = t["exit"]
        lr.append(ledger.settle(entry_ask=ef, exit_bid=max(ep-SLIPPAGE_INR,0),
                              lot=t["lots"], slippage=SLIPPAGE_INR, symbol=t["symbol"],
              trade_date=day.isoformat()))
    ld = ledger_card(lr)
    md = model_comparison(None)
    pg = {"panel": pnl_panel, "contract": cd, "ledger": ld, "model": md}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    wp = write_page(pg, OUT_DIR/"index.html")

    r = cleanse(wp.read_text(encoding="utf-8"))
    if r != wp.read_text(encoding="utf-8"):
        wp.write_text(r, encoding="utf-8")

    m = books.system_metrics(br_rows)
    print(f"session    {day}")
    print(f"decision   {br['total']} trades, wr {br['wr']}%")
    print(f"book       {len(br_rows)} rows")
    print(f"capital    ₹{CAPITAL_INR:,.0f}")
    print(f"P&L        ₹{br['pnl']:,}")
    print(f"win rate   {br['wr']}%")
    print(f"wrote {wp}")

if __name__ == "__main__":
    sys.exit(main())
