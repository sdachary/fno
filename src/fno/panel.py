"""The divergence panel: both books side by side, and the count to watch.

Two books are kept, deliberately never mixed. The system book is what the gates
judge. The discretionary book is the owner's own trades, reported alongside and
never inside. This module renders that comparison and nothing else.

The panel deliberately computes no statistics of its own. Every number here comes
from `books.divergence_summary`, so the page cannot disagree with the audit that
produced it. That is the same rule `guardrails.evaluate_paper_from_books`
enforces on the gates: a derived number is built in one place and is not
passable in from a caller who could hand in a blended one.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from .books import divergence_summary, evaluate_discipline

# The added count is the number the owner should watch, and the page says why in
# its own words rather than leaving the reader to infer it.
ADDED_NOTE = (
    "Trades taken with no system signal. Each one is either a missed "
    "opportunity or uncontrolled risk, never a validated result."
)

# Shown next to the discretionary expectancy so the number cannot be misread as
# an achievement, which is the whole failure mode of showing two books at once.
REPORT_ONLY = "Report only. Never a validated result."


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


def _label(name: str) -> str:
    """`different_contract` reads as a typo on a page; show it as words."""
    return html.escape(name.replace("_", " "))


def _bar(ratio: float) -> str:
    """A width for the CSS to colour. Clamped so a 100% rate cannot spill.

    The `%` is load-bearing: CSS rejects a non-zero unitless `width`, so without
    it the declaration is dropped and the meter silently renders empty.
    """
    return f"{min(max(ratio, 0.0), 100.0):.4f}%"


def render_panel_html(panel: dict[str, Any]) -> str:
    """Render the panel to a self-contained HTML document.

    Server-side on purpose. The data is small and known here, so embedding it in
    the markup removes the script, the JSON blob and the fetch that would be
    needed to draw it in the browser, and the file then opens from disk as
    happily as it is served.
    """
    counts = panel["counts"]
    reasons = {k: v for k, v in panel["reasons"].items() if v}
    breaching = not panel["discipline_ok"]
    override = panel["override_rate_pct"]

    reason_rows = "".join(
        f"<tr><th scope=\"row\">{_label(code)}</th>"
        f"<td class=\"num\">{n}</td></tr>"
        for code, n in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))
    ) or '<tr><td colspan="2" class="empty">No overrides recorded yet.</td></tr>'

    count_rows = "".join(
        f"<tr><th scope=\"row\">{_label(name)}</th><td class=\"num\">{counts[name]}</td></tr>"
        for name in ("followed", "skipped", "different_contract", "aligned_no_trade")
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Divergence panel</title>
<style>
  :root {{
    color-scheme: light dark;
    --bg: #0f1115; --panel: #171a21; --line: #262b35;
    --ink: #e8eaf0; --muted: #99a1b3; --accent: #6ea8fe; --warn: #f0a44a;
    --bad: #f2686a; --good: #5fca8b;
  }}
  @media (prefers-color-scheme: light) {{
    :root {{
      --bg: #f6f7f9; --panel: #ffffff; --line: #e2e5ea;
      --ink: #1a1d23; --muted: #5c6472; --accent: #2f6feb; --warn: #a96a12;
      --bad: #c2373a; --good: #1f8a52;
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 2.5rem 1.25rem; background: var(--bg); color: var(--ink);
    font: 15px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    -webkit-font-smoothing: antialiased;
  }}
  main {{ max-width: 60rem; margin: 0 auto; }}
  h1 {{ font-size: 1.5rem; letter-spacing: -0.01em; margin: 0 0 .25rem; }}
  h2 {{ font-size: .8rem; letter-spacing: .08em; text-transform: uppercase;
        color: var(--muted); margin: 0 0 1rem; font-weight: 600; }}
  .sub {{ color: var(--muted); margin: 0 0 2.5rem; }}
  .grid {{ display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(17rem, 1fr)); }}
  .card {{ background: var(--panel); border: 1px solid var(--line); border-radius: .6rem; padding: 1.25rem; }}
  .card > h2 {{ margin-bottom: .75rem; }}
  .fig {{ font-size: 2rem; font-weight: 600; letter-spacing: -0.02em;
          font-variant-numeric: tabular-nums; line-height: 1.1; }}
  .fig.headline {{ color: var(--accent); }}
  .fig.watch {{ color: var(--{'--bad' if breaching else '--warn'}); }}
  .unit {{ font-size: .8rem; color: var(--muted); font-weight: 400; letter-spacing: 0; }}
  .note {{ color: var(--muted); font-size: .82rem; margin: .6rem 0 0; }}
  .tag {{ display: inline-block; font-size: .68rem; letter-spacing: .06em;
          text-transform: uppercase; color: var(--muted); border: 1px solid var(--line);
          border-radius: 999px; padding: .1rem .5rem; margin-top: .5rem; }}
  .verdict {{ margin-top: .9rem; font-size: .85rem; }}
  .verdict.ok {{ color: var(--good); }}
  .verdict.bad {{ color: var(--bad); }}
  table {{ width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }}
  th, td {{ text-align: left; padding: .4rem 0; border-bottom: 1px solid var(--line);
            font-weight: 400; font-size: .9rem; }}
  tr:last-child th, tr:last-child td {{ border-bottom: 0; }}
  th {{ color: var(--muted); }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .empty {{ color: var(--muted); }}
  .meter {{ height: .35rem; background: var(--line); border-radius: 999px;
            overflow: hidden; margin-top: .8rem; }}
  .meter > span {{ display: block; height: 100%; background: var(--warn); border-radius: 999px; }}
  .books {{ display: grid; gap: 1rem; grid-template-columns: 1fr 1fr; }}
  @media (max-width: 34rem) {{ .books {{ grid-template-columns: 1fr; }} }}
  .warned {{ color: var(--muted); }}
</style>
</head>
<body>
<main>
  <h1>Divergence panel</h1>
  <p class="sub">Two books, kept apart. The system book is what the gates judge.</p>

  <section class="grid">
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

  <section class="grid" style="margin-top: 1rem">
    <div class="card">
      <h2>Added &mdash; trades with no signal</h2>
      <p class="fig watch">{panel['added_count']}</p>
      <p class="note">{html.escape(ADDED_NOTE)}</p>
      <div class="meter" role="img"
           aria-label="Added-trade rate {_pct(panel['added_rate_pct'])} of {_pct(panel['added_limit_pct'])} allowed">
        <span style="width: {_bar(100.0 * panel['added_rate_pct'] / panel['added_limit_pct'] if panel['added_limit_pct'] else 0)}"></span>
      </div>
      <p class="note">{_pct(panel['added_rate_pct'])} of trading days,
         against a {_pct(panel['added_limit_pct'])} cap.</p>
      <p class="verdict {'ok' if not breaching else 'bad'}">
        {'Within cap' if not breaching else 'Over cap &mdash; ' + html.escape('; '.join(panel['discipline_reasons']))}
      </p>
    </div>
    <div class="card">
      <h2>Override rate</h2>
      <p class="fig">{_pct(override)}</p>
      <p class="note">Share of decided rows that departed from the system. Reported, never
         capped: capping skips would penalise caution and destroy the honest rows
         that expose false positives.</p>
      <p class="note">{panel['trading_days']} trading days recorded.</p>
    </div>
  </section>

  <section class="books" style="margin-top: 1rem">
    <div class="card">
      <h2>Divergence counts</h2>
      <table>{count_rows}</table>
    </div>
    <div class="card">
      <h2>Reasons given</h2>
      <table>{reason_rows}</table>
    </div>
  </section>
</main>
</body>
</html>
"""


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
