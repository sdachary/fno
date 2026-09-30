"""The private page: divergence, contract, ledger, and model comparison.

The page is the owner's view of the paper account, and it is rendered server-side
into one self-contained HTML file. It has five sections:

- the **divergence panel**, both books side by side and the count to watch
- the **contract card**, either the chosen contract or the No-trade state
- the **ledger**, every trade priced through slippage and charges
- the **model comparison**, each model against the rules-only baseline

Two books are kept, deliberately never mixed. The system book is what the gates
judge. The discretionary book is the owner's own trades, reported alongside and
never inside.

The page deliberately computes no statistics of its own. Every number here comes
from the module that owns it — `books.divergence_summary` for the divergence
figures, `contract.select_contract` for the contract and its risk,
`ledger.settle` for each trade — so the page cannot disagree with the audit that
produced it. That is the same rule `guardrails.evaluate_paper_from_books`
enforces on the gates: a derived number is built in one place and is not
passable in from a caller who could hand in a blended one. The one exception is
the ledger footer, which sums the rows printed directly above it, so a reader can
add the column up and get the total.

Nothing here invents a figure it was not given. An absent expectancy is a dash,
not a zero. A model set that has not been evaluated says so, rather than
rendering a comparison that would look like a result.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from .books import divergence_summary, evaluate_discipline
from .contract import NoViableContract

# The added count is the number the owner should watch, and the page says why in
# its own words rather than leaving the reader to infer it.
ADDED_NOTE = (
    "Trades taken with no system signal. Each one is either a missed "
    "opportunity or uncontrolled risk, never a validated result."
)

# Shown next to the discretionary expectancy so the number cannot be misread as
# an achievement, which is the whole failure mode of showing two books at once.
REPORT_ONLY = "Report only. Never a validated result."

# Declining to trade is a result, not a gap. Saying so stops an empty card being
# read as "the pipeline broke" and stops a filled one being read as a must-trade.
NO_TRADE_NOTE = (
    "No contract cleared the filters. Declining to trade is the correct output "
    "when nothing fits the risk limit and the liquidity floor, so this is a "
    "result rather than a failure to find something."
)

# What the model set has to beat, and the honest phrasing for each of the three
# states the comparison can actually be in. "Not yet evaluated" is deliberately
# distinct from "did not beat the baseline": the first is missing evidence and
# the second is evidence of no edge, and collapsing them would let an untested
# model set read as a rejected one or worse, as a validated one.
MODEL_NOTE = (
    "A model earns its place by beating the rules-only baseline after charges. "
    "No model has been evaluated yet, so there is no comparison to show."
)
MODEL_PENDING = "Not yet evaluated — no model has run."
MODEL_NO_EDGE = "Evaluated — no model beat the rules-only baseline after charges."
MODEL_EDGE = "Evaluated — at least one model beat the rules-only baseline after charges."
MODEL_NO_BASELINE = "No rules-only baseline supplied, so there is nothing to compare against."

# Marks the row a model has to beat. Not a score: it is the control.
BASELINE_ROLE = "baseline"


def divergence_panel(trades: list[dict[str, Any]], max_added_rate_pct: float) -> dict[str, Any]:
    """Assemble the panel from the book, reusing the audit's own numbers.

    `max_added_rate_pct` is the cap on trades taken with no system signal. The
    `added` count is meaningless without whether it breaches the cap, so the
    verdict travels with the count.
    """
    summary = divergence_summary(trades)
    ok, reasons = evaluate_discipline(summary, max_added_rate_pct)
    return {
        **summary,
        "added_count": summary["counts"]["added"],
        "added_limit_pct": max_added_rate_pct,
        "discipline_ok": ok,
        "discipline_reasons": reasons,
        "added_note": ADDED_NOTE,
        "report_only": REPORT_ONLY,
    }


def contract_card(outcome: dict[str, Any] | NoViableContract) -> dict[str, Any]:
    """Build the contract card from whatever the selector produced.

    Takes the success value or the `NoViableContract` it raised, because those
    two are the whole contract: a card that could only show a trade would be
    blank exactly when the selector is doing its job. The rejection counts come
    with the exception precisely so the page can say *why* nothing was picked,
    since "no trade today" without the reason is indistinguishable from a broken
    pipeline.

    No figure is recomputed here. Entry, stop, target and maximum loss are the
    selector's own, so the card cannot quote a different risk than the one the
    gate checked.
    """
    if isinstance(outcome, NoViableContract):
        reasons = {k: v for k, v in outcome.reasons.items() if v}
        return {
            "state": "no_trade",
            "reasons": reasons,
            "rejected_total": sum(reasons.values()),
            "no_trade_note": NO_TRADE_NOTE,
        }

    rejected = {k: v for k, v in outcome.get("rejected", {}).items() if v}
    return {
        "state": "trade",
        "selection": outcome,
        "reasons": rejected,
        "rejected_total": sum(rejected.values()),
    }


def undecided_card(refusal: str) -> dict[str, Any]:
    """The state where the inputs never arrived, so no decision was possible.

    Distinct from the no-trade state on purpose. A no-trade means the system had
    a chain, priced the risk, and declined — declining is a result. An undecided
    day means there was nothing to judge, and rendering it as "declined on risk
    grounds" would credit the system with discipline it never exercised. It also
    carries no rejection counts, because no candidate was examined; a count here
    would be a number nobody measured.
    """
    return {"state": "undecided", "refusal": refusal, "no_trade_note": NO_TRADE_NOTE}


def ledger_card(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the ledger from `ledger.settle` rows.

    Each row keeps its own itemised charges, because a total alone cannot be
    checked against a broker statement when the two disagree, and the whole point
    of itemising them was to make that disagreement traceable.

    The footer is the sum of the rows printed above it, not a figure imported
    from somewhere else. That is the one place the page does arithmetic on
    displayed numbers, and it is deliberately the arithmetic a reader could
    perform by hand, so the total can be disbelieved on sight.
    """
    if not isinstance(rows, list):
        raise ValueError("rows must be a list of settle() rows")
    priced: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        missing = [
            key
            for key in ("entry_fill", "exit_fill", "gross_pnl_inr", "net_pnl_inr", "max_loss_inr", "charges")
            if key not in row
        ]
        if missing:
            raise ValueError(f"ledger row {index} is missing {', '.join(missing)}")
        priced.append(row)

    net = sum(float(r["net_pnl_inr"]) for r in priced)
    charges = sum(float(r["charges"]["total"]) for r in priced)
    return {
        "rows": priced,
        "trade_count": len(priced),
        "net_total": net,
        "charges_total": charges,
        "gross_total": net + charges,
        "wins": sum(1 for r in priced if r["net_pnl_inr"] > 0),
        "losses": sum(1 for r in priced if r["net_pnl_inr"] < 0),
    }


def model_comparison(entries: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Compare each model against the rules-only baseline.

    The baseline is the control, and a model that does not beat it after charges
    is not a result — it is a cost. So the verdict is derived from the numbers
    rather than left to the reader, and it distinguishes three states that must
    not be collapsed: nothing evaluated yet, evaluated with no edge, and a model
    that did beat the control. The go-live gate depends on this distinction, so
    a missing comparison cannot quietly read as a passed one.

    A model is credited only on a strictly better expectancy with a non-zero
    trade count, because an expectancy computed from no trades is not a small
    number, it is an absent one, and treating it as a score would reward a model
    for having produced no evidence.
    """
    entries = list(entries or [])
    if not entries:
        return {
            "state": "pending",
            "rows": [],
            "verdict": MODEL_PENDING,
            "note": MODEL_NOTE,
            "baseline": None,
        }

    baseline = next((e for e in entries if e.get("role") == BASELINE_ROLE), None)
    rows = [e for e in entries if e.get("role") != BASELINE_ROLE]

    if baseline is None:
        return {
            "state": "no_baseline",
            "rows": rows,
            "verdict": MODEL_NO_BASELINE,
            "note": MODEL_NOTE,
            "baseline": None,
        }

    def expectancy(entry: dict[str, Any]) -> float | None:
        trades = entry.get("trades") or 0
        if not trades:
            return None
        return entry.get("net_expectancy")

    base_exp = expectancy(baseline)
    if base_exp is None:
        return {
            "state": "no_baseline",
            "rows": rows,
            "verdict": MODEL_NO_BASELINE,
            "note": MODEL_NOTE,
            "baseline": baseline,
        }

    scored = [e for e in rows if expectancy(e) is not None]
    if not scored:
        return {
            "state": "pending",
            "rows": rows,
            "verdict": MODEL_PENDING,
            "note": MODEL_NOTE,
            "baseline": baseline,
        }

    winners = [e for e in scored if float(expectancy(e)) > base_exp]
    return {
        "state": "edge" if winners else "no_edge",
        "rows": rows,
        "winners": [e["name"] for e in winners],
        "baseline": baseline,
        "baseline_expectancy": base_exp,
        "verdict": MODEL_EDGE if winners else MODEL_NO_EDGE,
        "note": MODEL_NOTE,
    }


def _signed_rupees(value: float | None) -> str:
    """Format money, or say plainly that there is no figure yet.

    A zero is a real result and a missing one is not, so they must not look the
    same. `None` becomes an em dash rather than a rupee zero.
    """
    if value is None:
        return "—"
    return f"{'+' if value >= 0 else '−'}₹{abs(value):,.0f}"


def _pct(value: float) -> str:
    return f"{value:.1f}%"


def _rupees(value: float | None) -> str:
    """A plain cost, unsigned. A loss carries its sign, a cost never does."""
    return "—" if value is None else f"₹{value:,.2f}"


def _premium(value: float | None) -> str:
    """A premium is quoted per point, so it keeps its decimals.

    Rounding a premium to whole rupees would erase the difference between a
    strike the owner can afford and one they cannot, which is the entire
    decision this card reports.
    """
    return "—" if value is None else f"₹{value:,.2f}"


def _label(name: str) -> str:
    """`different_contract` reads as a typo on a page; show it as words."""
    return html.escape(name.replace("_", " "))


def _bar(ratio: float) -> str:
    """A width for the CSS to colour. Clamped so a 100% rate cannot spill.

    The `%` is load-bearing: CSS rejects a non-zero unitless `width`, so without
    it the declaration is dropped and the meter silently renders empty.
    """
    return f"{min(max(ratio, 0.0), 100.0):.4f}%"


def _contract_body(card: dict[str, Any]) -> str:
    """The contract card, or the No-trade state with the reason it declined."""
    if card["state"] == "undecided":
        return f"""<section class="card">
  <h2>Undecided</h2>
  <p class="fig">{html.escape(card['refusal'])}</p>
  <p class="note">No candidate was examined, so nothing was rejected and no
  expectancy exists for this session.</p>
</section>"""

    if card["state"] == "no_trade":
        reasons = "".join(
            f"<tr><th scope=\"row\">{_label(code)}</th>"
            f"<td class=\"num\">{n}</td></tr>"
            for code, n in sorted(card["reasons"].items(), key=lambda kv: (-kv[1], kv[0]))
        )
        return f"""<section class="card">
  <h2>No trade</h2>
  <p class="fig">{html.escape(NO_TRADE_NOTE)}</p>
  <table>{reasons}</table>
  <p class="note">{card['rejected_total']} candidate(s) rejected.</p>
</section>"""

    s = card["selection"]
    cells = [
        ("Contract", html.escape(str(s["contract"]))),
        ("Expiry", f"{html.escape(str(s['expiry']))} &middot; {s['dte']} DTE"),
        ("Entry", f"{_premium(s['entry_fill'])} &times; lot {s['lot']}"),
        ("Stop", f"{_premium(s['stop_premium'])} &middot; "
                 f"{_signed_rupees(-s['stop_loss_inr'])} at risk"),
        ("Target", f"{_premium(s['target_premium'])} &middot; "
                   f"{_signed_rupees(s['net_target_inr'])} net"),
        ("Round-trip charges", _rupees(s["charges"]["total"])),
    ]
    grid = "".join(
        f"<div class=\"pair\"><dt>{name}</dt><dd>{value}</dd></div>" for name, value in cells
    )
    return f"""<section class="card">
  <h2>Contract</h2>
  <dl class="grid2">{grid}</dl>
  <p class="fig watch">Max loss {_rupees(s['max_loss_inr'])}</p>
  <p class="note">Premium plus the round trip. The premium must rise
     {_pct(s['required_move_pct'])} to reach the target &mdash; the further
     out-of-the-money the strike, the larger that move, and the more it stops
     being a system.</p>
  {f'<p class="note">{card["rejected_total"]} candidate(s) rejected.</p>' if card["rejected_total"] else ''}
</section>"""


def _ledger_body(ledger: dict[str, Any]) -> str:
    """Every trade, priced through slippage and charges, with a checkable total."""
    if not ledger["trade_count"]:
        return """<section class="card">
  <h2>Ledger</h2>
  <p class="fig">—</p>
  <p class="note">No trades recorded yet.</p>
</section>"""

    running = 0.0
    lines = []
    for r in ledger["rows"]:
        running += float(r["net_pnl_inr"])
        lines.append(
            "<tr>"
            f"<td>{html.escape(str(r.get('date', '—')))}</td>"
            f"<td>{html.escape(str(r.get('symbol', '—')))}</td>"
            f"<td class=\"num\">{_premium(r['entry_fill'])}</td>"
            f"<td class=\"num\">{_premium(r['exit_fill'])}</td>"
            f"<td class=\"num\">{_signed_rupees(r['gross_pnl_inr'])}</td>"
            f"<td class=\"num\">{_rupees(r['charges']['total'])}</td>"
            f"<td class=\"num\">{_signed_rupees(r['net_pnl_inr'])}</td>"
            f"<td class=\"num\">{_signed_rupees(running)}</td>"
            "</tr>"
        )

    return f"""<section class="card">
  <h2>Ledger</h2>
  <table>
    <thead><tr><th>Date</th><th>Contract</th><th class="num">In</th>
      <th class="num">Out</th><th class="num">Gross</th><th class="num">Charges</th>
      <th class="num">Net</th><th class="num">Running</th></tr></thead>
    <tbody>{''.join(lines)}</tbody>
  </table>
  <p class="note">{ledger['trade_count']} trade(s) &middot;
     {ledger['wins']} won, {ledger['losses']} lost &middot;
     charges {_rupees(ledger['charges_total'])}</p>
  <p class="fig headline">Net {_signed_rupees(ledger['net_total'])}</p>
</section>"""


def _model_body(comparison: dict[str, Any]) -> str:
    """Each model against the rules-only baseline, or an honest pending state."""
    if comparison["state"] in ("pending", "no_baseline"):
        return f"""<section class="card">
  <h2>Model comparison</h2>
  <p class="fig">{html.escape(comparison['verdict'])}</p>
  <p class="note">{html.escape(MODEL_NOTE)}</p>
</section>"""

    base = comparison["baseline"]
    base_exp = comparison["baseline_expectancy"]
    lines = [
        f"<tr><th scope=\"row\">{html.escape(str(base['name']))}"
        f" <span class=\"tag\">baseline</span></th>"
        f"<td class=\"num\">{base.get('trades', 0)}</td>"
        f"<td class=\"num\">{_signed_rupees(base_exp)}</td>"
        f"<td class=\"num\">control</td></tr>"
    ]
    for e in comparison["rows"]:
        trades = e.get("trades") or 0
        exp = e.get("net_expectancy") if trades else None
        verdict = (
            "&mdash;"
            if exp is None
            else ("beats baseline" if float(exp) > base_exp else "does not beat baseline")
        )
        lines.append(
            f"<tr><th scope=\"row\">{html.escape(str(e['name']))}</th>"
            f"<td class=\"num\">{trades}</td>"
            f"<td class=\"num\">{_signed_rupees(exp)}</td>"
            f"<td class=\"num\">{verdict}</td></tr>"
        )

    return f"""<section class="card">
  <h2>Model comparison</h2>
  <table>
    <thead><tr><th>Model</th><th class="num">Trades</th>
      <th class="num">Net expectancy</th><th class="num">After charges</th></tr></thead>
    <tbody>{''.join(lines)}</tbody>
  </table>
  <p class="verdict {'ok' if comparison['state'] == 'edge' else 'bad'}">
    {html.escape(comparison['verdict'])}</p>
</section>"""


# One stylesheet, shared by the standalone panel and the full page. Two copies
# would drift, and a page that styles its own sections differently from the panel
# it embeds is exactly the "two disagreeing implementations" problem this module
# exists to avoid.
STYLE = """    :root {
      color-scheme: light dark;
      --bg: #0f1115; --panel: #171a21; --line: #262b35;
      --ink: #e8eaf0; --muted: #99a1b3; --accent: #6ea8fe; --warn: #f0a44a;
      --bad: #f2686a; --good: #5fca8b;
    }
    @media (prefers-color-scheme: light) {
      :root {
        --bg: #f6f7f9; --panel: #ffffff; --line: #e2e5ea;
        --ink: #1a1d23; --muted: #5c6472; --accent: #2f6feb; --warn: #a96a12;
        --bad: #c2373a; --good: #1f8a52;
      }
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 2.5rem 1.25rem; background: var(--bg); color: var(--ink);
      font: 15px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      -webkit-font-smoothing: antialiased;
    }
    main { max-width: 60rem; margin: 0 auto; }
    h1 { font-size: 1.5rem; letter-spacing: -0.01em; margin: 0 0 .25rem; }
    h2 { font-size: .8rem; letter-spacing: .08em; text-transform: uppercase;
          color: var(--muted); margin: 0 0 1rem; font-weight: 600; }
    .sub { color: var(--muted); margin: 0 0 2.5rem; }
    .grid { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(17rem, 1fr)); }
    .card { background: var(--panel); border: 1px solid var(--line); border-radius: .6rem; padding: 1.25rem; }
    .card > h2 { margin-bottom: .75rem; }
    .fig { font-size: 2rem; font-weight: 600; letter-spacing: -0.02em;
            font-variant-numeric: tabular-nums; line-height: 1.1; }
    .fig.headline { color: var(--accent); }
    .fig.watch { color: var(--warn); }
    .unit { font-size: .8rem; color: var(--muted); font-weight: 400; letter-spacing: 0; }
    .note { color: var(--muted); font-size: .82rem; margin: .6rem 0 0; }
    .tag { display: inline-block; font-size: .68rem; letter-spacing: .06em;
            text-transform: uppercase; color: var(--muted); border: 1px solid var(--line);
            border-radius: 999px; padding: .1rem .5rem; margin-top: .5rem; }
    .verdict { margin-top: .9rem; font-size: .85rem; }
    .verdict.ok { color: var(--good); }
    .verdict.bad { color: var(--bad); }
    table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
    th, td { text-align: left; padding: .4rem 0; border-bottom: 1px solid var(--line);
              font-weight: 400; font-size: .9rem; }
    tr:last-child th, tr:last-child td { border-bottom: 0; }
    th { color: var(--muted); }
    td.num { text-align: right; font-variant-numeric: tabular-nums; }
    .empty { color: var(--muted); }
    .meter { height: .35rem; background: var(--line); border-radius: 999px;
              overflow: hidden; margin-top: .8rem; }
    .meter > span { display: block; height: 100%; background: var(--warn); border-radius: 999px; }
    .books { display: grid; gap: 1rem; grid-template-columns: 1fr 1fr; }
    @media (max-width: 34rem) { .books { grid-template-columns: 1fr; } }
    .warned { color: var(--muted); }"""


def _document(title: str, heading: str, subtitle: str, body: str) -> str:
    """Wrap sections in one self-contained document.

    Server-side on purpose. The data is small and known here, so embedding it in
    the markup removes the script, the JSON blob and the fetch that would be
    needed to draw it in the browser, and the file then opens from disk as
    happily as it is served.
    """
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        f"<style>\n{STYLE}\n</style>\n"
        "</head>\n"
        "<body>\n"
        "<main>\n"
        f"  <h1>{html.escape(heading)}</h1>\n"
        f'  <p class="sub">{html.escape(subtitle)}</p>\n'
        f"{body}\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _panel_body(panel: dict[str, Any]) -> str:
    """The divergence sections, so the panel and the page render them identically."""
    counts = panel["counts"]
    reasons = {k: v for k, v in panel["reasons"].items() if v}
    breaching = not panel["discipline_ok"]
    override = panel["override_rate_pct"]

    reason_rows = "".join(
        f'<tr><th scope="row">{_label(code)}</th><td class="num">{n}</td></tr>'
        for code, n in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))
    ) or '<tr><td colspan="2" class="empty">No overrides recorded yet.</td></tr>'

    count_rows = "".join(
        f'<tr><th scope="row">{_label(name)}</th><td class="num">{counts[name]}</td></tr>'
        for name in ("followed", "skipped", "different_contract", "aligned_no_trade")
    )

    meter = (
        100.0 * panel["added_rate_pct"] / panel["added_limit_pct"]
        if panel["added_limit_pct"]
        else 0.0
    )
    cap_line = (
        "Within cap"
        if not breaching
        else "Over cap &mdash; " + html.escape("; ".join(panel["discipline_reasons"]))
    )
    meter_var = "--bad" if breaching else "--warn"

    return f"""  <section class="grid">
    <div class="card">
      <h2>Expectancy &middot; system</h2>
      <p class="fig headline">{_signed_rupees(panel['system_expectancy'])}</p>
      <p class="note">Per closed trade. This is the figure the gates judge.</p>
    </div>
    <div class="card">
      <h2>Expectancy &middot; discretionary</h2>
      <p class="fig">{_signed_rupees(panel['discretionary_expectancy'])}</p>
      <p class="note">Per closed trade.</p>
      <p class="tag">{html.escape(REPORT_ONLY)}</p>
    </div>
  </section>

  <section class="grid">
    <div class="card">
      <h2>Added &mdash; trades with no signal</h2>
      <p class="fig watch">{panel['added_count']}</p>
      <p class="note">{html.escape(ADDED_NOTE)}</p>
      <div class="meter" role="img" aria-label="Added-trade rate {_pct(panel['added_rate_pct'])} of {_pct(panel['added_limit_pct'])} allowed">
        <span style="width: {_bar(meter)}; background: var({meter_var})"></span>
      </div>
      <p class="note">{_pct(panel['added_rate_pct'])} of trading days, against a {_pct(panel['added_limit_pct'])} cap.</p>
      <p class="verdict {'bad' if breaching else 'ok'}">{cap_line}</p>
    </div>
    <div class="card">
      <h2>Override rate</h2>
      <p class="fig">{_pct(override)}</p>
      <p class="note">Share of decided rows that departed from the system. Reported, never capped:
         capping skips would penalise caution and destroy the honest rows that expose false positives.</p>
      <p class="note">{panel['trading_days']} trading days recorded.</p>
    </div>
  </section>

  <section class="books">
    <div class="card">
      <h2>Divergence counts</h2>
      <table>{count_rows}</table>
    </div>
    <div class="card">
      <h2>Reasons given</h2>
      <table>{reason_rows}</table>
    </div>
  </section>"""


def render_panel_html(panel: dict[str, Any]) -> str:
    """The divergence panel as a standalone document."""
    return _document(
        "Divergence panel",
        "Divergence panel",
        "Two books, kept apart. The system book is what the gates judge.",
        _panel_body(panel),
    )


def render_page_html(page: dict[str, Any]) -> str:
    """The whole private page from the four already-built sections.

    `page` takes the section dicts, so a caller assembles each from the module
    that owns its numbers and the renderer only lays them out. Order follows the
    order the decision is made: what to trade or why not, what it cost, and
    finally whether the models earned their place.

    The divergence sections come from the same `_panel_body` the standalone panel
    uses, so the two files cannot disagree.
    """
    return _document(
        "fno paper account",
        "fno paper account",
        "Paper only. What to trade, what it cost, and whether the models earned it.",
        "\n".join(
            [
                _panel_body(page["panel"]),
                _contract_body(page["contract"]),
                _ledger_body(page["ledger"]),
                _model_body(page["model"]),
            ]
        ),
    )


def write_panel(
    trades: list[dict[str, Any]], path: str | Path, max_added_rate_pct: float
) -> Path:
    """Write the panel to `path` as one self-contained file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_panel_html(divergence_panel(trades, max_added_rate_pct)), encoding="utf-8"
    )
    return target


def write_page(page: dict[str, Any], path: str | Path) -> Path:
    """Write the full page to `path` as one self-contained file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_page_html(page), encoding="utf-8")
    return target
