"""Trade books: what the system suggested versus what was actually taken.

Two books, kept strictly apart:

- **System book** — every suggestion, taken or not. This is the only evidence the
  go/no-go gates are allowed to judge. A discretionary trade in this book is a
  rule violation by definition, because taking it means overriding the system.
- **Discretionary book** — what the owner actually did, every override, skip and
  added trade, each with a reason.

The delta between them is the learning signal, and the reason codes are what make
it aggregatable: free text cannot be tallied, so a closed set is used and the note
is optional extra detail.

Two invariants this module enforces, both fail-closed:

1. Gate metrics come from the system book only. `system_metrics` derives them
   and `evaluate_paper_from_books` is the only entry point that takes a book, so
   the book-derived numbers cannot be passed in by hand and a blended
   expectancy is not reachable.
2. Every divergence owes a reason from the closed set, not just the
   discretionary ones. "I just felt like it" is exactly the row that needs
   explaining, and a system row that was skipped or repriced is the one most
   likely to go unexplained. A reason outside the set is rejected too, because
   the tally skips unknown codes and would report the row as covered.

The second invariant plus `evaluate_config_segmentation` is what makes it safe to
learn from mistakes. Tuning conditions on the same window being validated is
self-referencing, so a config change mid-window is refused rather than absorbed.
"""

from __future__ import annotations

from math import isfinite
from typing import Any

PROVENANCES = ("system", "discretionary")
SUGGESTIONS = ("TAKE", "NO_TRADE")
ACTIONS = ("TAKE", "SKIP", "NONE")

# Each reason maps to a different fix. `bad_setup` means tune the gate, `gut_call`
# means fix discipline rather than logic, `data_doubt` means investigate the
# pipeline. Collapsing them would hide which one is actually wrong.
REASONS = (
    "bad_setup",
    "better_contract",
    "late_entry",
    "data_doubt",
    "gut_call",
    "other",
)

DIVERGENCE = (
    "followed",
    "different_contract",
    "skipped",
    "added",
    "aligned_no_trade",
)

# The categories that owe a reason. `followed` and `aligned_no_trade` agreed with
# the system, so there is nothing to explain.
REASON_REQUIRED = ("skipped", "added", "different_contract")


def _classify(trade: dict[str, Any]) -> str:
    """Map suggestion plus action onto one divergence category."""
    suggestion = trade["suggestion"]
    action = trade["action"]
    if suggestion == "NO_TRADE":
        return "added" if action == "TAKE" else "aligned_no_trade"
    if action == "SKIP":
        return "skipped"
    if trade.get("system_contract") and trade.get("contract") != trade["system_contract"]:
        return "different_contract"
    return "followed"


def _validate(trade: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if trade.get("provenance") not in PROVENANCES:
        reasons.append(f"provenance must be one of {PROVENANCES}")
    if trade.get("suggestion") not in SUGGESTIONS:
        reasons.append(f"suggestion must be one of {SUGGESTIONS}")
    if trade.get("action") not in ACTIONS:
        reasons.append(f"action must be one of {ACTIONS}")

    if trade.get("action") == "SKIP" and trade.get("suggestion") == "NO_TRADE":
        reasons.append("cannot skip a NO_TRADE suggestion")

    # A reason that is not in the closed set is worse than no reason at all: it
    # fails the tally silently, so the override looks explained in the record and
    # absent in the audit.
    if trade.get("reason") and trade.get("reason") not in REASONS:
        reasons.append(f"reason must be one of {REASONS}")

    # Every divergence owes a reason, not just the discretionary ones. A system
    # row that was skipped or repriced is precisely the row the override audit
    # has to explain, and it is the one most likely to be skipped by whoever is
    # filling the log. Checked here rather than at tally time because a missing
    # reason is only detectable while the row is still in hand.
    if (
        trade.get("provenance") not in PROVENANCES
        or trade.get("suggestion") not in SUGGESTIONS
        or trade.get("action") not in ACTIONS
    ):
        return reasons  # enums are wrong; the category is not yet meaningful
    if trade["provenance"] == "discretionary" and not trade.get("reason"):
        reasons.append("discretionary trade requires a reason code")
    elif not trade.get("reason") and _classify(trade) in REASON_REQUIRED:
        reasons.append(f"{_classify(trade)} trade requires a reason code")

    pnl = trade.get("net_pnl_inr")
    if pnl is not None and (
        isinstance(pnl, bool)
        or not isinstance(pnl, (int, float))
        or (isinstance(pnl, float) and not isfinite(pnl))
    ):
        reasons.append("net_pnl_inr must be a finite number or null")

    if not isinstance(trade.get("date"), str) or not trade["date"]:
        reasons.append("date must be a non-empty ISO string")
    return reasons


def validate_book(trades: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """Validate every trade record. Any bad row fails the whole book."""
    reasons: list[str] = []
    for index, trade in enumerate(trades):
        if not isinstance(trade, dict):
            reasons.append(f"trade {index} is not a record")
            continue
        for reason in _validate(trade):
            reasons.append(f"trade {index} ({trade.get('date', '?')}): {reason}")
    return not reasons, reasons


def system_book(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return only the system rows, after validating the whole book."""
    ok, reasons = validate_book(trades)
    if not ok:
        raise ValueError("; ".join(reasons))
    return [t for t in trades if t["provenance"] == "system"]


def system_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Build gate-ready metrics from the system book only.

    Discretionary rows are excluded here. Reach the gate through
    `evaluate_paper_from_books`, which takes this book's numbers rather than
    accepting them, so mixing books is not reachable by accident.
    """
    rows = system_book(trades)
    # A settlement is an append-only correction row pointing at its entry, not
    # an edit of that entry. Both shapes count as closed; counting only TAKE
    # rows would keep settled paper trades invisible forever.
    closed = [
        r for r in rows
        if r.get("net_pnl_inr") is not None
        and (r.get("settlement_of") or r["action"] == "TAKE")
    ]
    pnls = [float(r["net_pnl_inr"]) for r in closed]
    return {
        "closed_trades": len(closed),
        "trading_days": len({r["date"] for r in rows}),
        "net_pnl_inr": sum(pnls),
        "net_expectancy": (sum(pnls) / len(pnls)) if pnls else None,
    }


def divergence_summary(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Count divergences and tally each book's realised expectancy.

    The `added` count is the number the owner should watch: those are trades
    taken with no system signal, and each one is either a missed opportunity or
    an uncontrolled risk, never a validated result.
    """
    ok, reasons = validate_book(trades)
    if not ok:
        raise ValueError("; ".join(reasons))

    counts = dict.fromkeys(DIVERGENCE, 0)
    reasons_tally = dict.fromkeys(REASONS, 0)
    book_pnl: dict[str, list[float]] = {"system": [], "discretionary": []}

    for trade in trades:
        if trade.get("settlement_of"):
            # A close is not a second decision: counting it as a TAKE or a
            # NO_TRADE would double-count trades and invent discipline.
            continue
        counts[_classify(trade)] += 1
        if trade.get("reason") in reasons_tally:
            reasons_tally[trade["reason"]] += 1
        pnl = trade.get("net_pnl_inr")
        if trade["action"] == "TAKE" and pnl is not None:
            book_pnl[trade["provenance"]].append(float(pnl))

    def expectancy(values: list[float]) -> float | None:
        return sum(values) / len(values) if values else None

    overrides = counts["added"] + counts["skipped"] + counts["different_contract"]
    decided = counts["followed"] + overrides
    trading_days = len({t["date"] for t in trades})
    return {
        "counts": counts,
        "reasons": reasons_tally,
        "system_expectancy": expectancy(book_pnl["system"]),
        "discretionary_expectancy": expectancy(book_pnl["discretionary"]),
        "override_rate_pct": (100.0 * overrides / decided) if decided else 0.0,
        "added_rate_pct": (100.0 * counts["added"] / trading_days) if trading_days else 0.0,
        "trading_days": trading_days,
    }


def evaluate_discipline(
    summary: dict[str, Any], max_added_rate_pct: float
) -> tuple[bool, list[str]]:
    """Cap trades taken with no system signal.

    Only `added` is capped, and never the blended override rate. Capping skips
    would penalise caution: the owner would start taking setups they distrust to
    protect a score, which does not corrupt the system book (a taken suggestion
    is recorded accurately either way) but destroys the honest `skipped` rows —
    the very rows that expose false positives. `skipped` and
    `different_contract` are reported, not capped.
    """
    rate = summary["added_rate_pct"]
    if rate > max_added_rate_pct:
        return False, [
            f"added-trade rate {rate:.1f}% of trading days exceeds maximum "
            f"{max_added_rate_pct}%"
        ]
    return True, []


def evaluate_config_segmentation(trades: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """Refuse a test window that spans more than one config version.

    Reviewing mistakes and then changing the conditions that produced them, on
    the same window being validated, makes the evidence self-referencing. So a
    mid-window config change is surfaced instead of absorbed: either the window
    restarts, or the result is reported as segmented and judged segment by
    segment.
    """
    versions = {t.get("config_version") for t in trades} - {None, ""}
    if len(versions) <= 1:
        return True, []
    return False, [
        f"window spans {len(versions)} config versions: {sorted(versions)}; "
        "restart the window or report it segmented"
    ]
