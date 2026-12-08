"""Held-out finance eval set for the embedding model (KAN-269).

Kept separate from the training corpus on purpose: `corpus.py` generates what the
model learns from, this file is what it is judged on. If the two overlapped, a
fine-tune would score well by memorising its own teacher and the gate in
`run_eval.py` would mean nothing.

Each row is a query and the corpus record it must retrieve, plus a distractor
that shares the vocabulary. The topics mirror the six corpus topics, because the
question the product asks is "does the model tell these apart", not "can it rank
unrelated sentences".
"""

from __future__ import annotations

from typing import Any

# (query, expected record text, hard distractor). The signatures match
# corpus.query_for() so the same model can be scored on train- and eval-shaped
# input without a different prompt format.
EVAL_ROWS: list[dict[str, str]] = [
    {
        "topic": "gst_invoice",
        "query": "What are the CGST and SGST on an intra-state supply of 10,000 at 18%?",
        "expected": "Taxable value 10,000.00, intra-state, so CGST 900.00 and SGST 900.00; invoice total 11,800.00.",
        "distractor": "Taxable value 10,000.00, inter-state, so IGST 1,800.00; invoice total 11,800.00.",
    },
    {
        "topic": "gst_invoice",
        "query": "What is the IGST on an inter-state supply of 25,000 at 12%?",
        "expected": "Taxable value 25,000.00, inter-state, so IGST 3,000.00; invoice total 28,000.00.",
        "distractor": "Taxable value 25,000.00, intra-state, so CGST 1,500.00 and SGST 1,500.00; invoice total 28,000.00.",
    },
    {
        "topic": "gst_invoice",
        "query": "What GST applies to a 28% slab item invoiced at 5,000 within the state?",
        "expected": "Taxable value 5,000.00 at 28%, intra-state: CGST 700.00, SGST 700.00, total 6,400.00.",
        "distractor": "Taxable value 5,000.00 at 18%, intra-state: CGST 450.00, SGST 450.00, total 5,900.00.",
    },
    {
        "topic": "gst_invoice",
        "query": "On a zero-rated export invoice, is any GST charged?",
        "expected": "Export supply, zero-rated: no IGST, no CGST, no SGST; invoice total equals the taxable value.",
        "distractor": "Exempt domestic supply: no GST charged, and no input tax credit on inputs.",
    },
    {
        "topic": "gst_service",
        "query": "For an accounting retainer with place of supply outside the state, which tax applies?",
        "expected": "Service invoice for a monthly accounting retainer, place of supply outside the state: IGST at 18%.",
        "distractor": "Service invoice for a monthly accounting retainer, place of supply within the state: CGST and SGST at 9% each.",
    },
    {
        "topic": "gst_service",
        "query": "Under reverse charge on freight charges, who pays the tax?",
        "expected": "Freight and transport service under reverse charge: the recipient pays the GST, the supplier bills the value only.",
        "distractor": "Freight and transport service, forward charge: the supplier charges 5% GST on the invoice.",
    },
    {
        "topic": "gst_service",
        "query": "What is the GST rate on a works contract for civil repair?",
        "expected": "Works contract for civil repair: 18% GST on the service value.",
        "distractor": "Works contract for civil repair for a government body: 12% GST on the service value.",
    },
    {
        "topic": "income_tax",
        "query": "Salary of 12 lakh under the new regime, how much tax is payable?",
        "expected": "New regime, gross 12,00,000: after the 75,000 standard deduction, taxable 11,25,000 falls under the 87A rebate, so only 4% cess is payable.",
        "distractor": "New regime, gross 20,00,000: no 87A rebate, slab tax plus 4% cess is payable in full.",
    },
    {
        "topic": "income_tax",
        "query": "Gross 20 lakh new regime, is the section 87A rebate available?",
        "expected": "New regime, gross 20,00,000: taxable is above 12,00,000, so no section 87A rebate; slab tax plus 4% cess.",
        "distractor": "New regime, gross 12,00,000: taxable is within the 87A limit, so the rebate applies and only cess remains.",
    },
    {
        "topic": "income_tax",
        "query": "For a 6 lakh salary, how do the old and new regimes differ?",
        "expected": "Old regime, gross 6,00,000: taxable 5,25,000 after standard deduction, taxed at 5% above 2,50,000 with 4% cess.",
        "distractor": "New regime, gross 6,00,000: taxable 5,25,000 is below the 87A limit, so only cess is payable.",
    },
    {
        "topic": "transaction",
        "query": "A customer receipt by UPI belongs to which ledger head?",
        "expected": "Customer receipt by UPI: a credit against receivables, matched to the bank statement line.",
        "distractor": "Vendor payment by UPI: a debit against expenses, matched to the bank statement line.",
    },
    {
        "topic": "transaction",
        "query": "Is a salary payout by NEFT a debit or a credit?",
        "expected": "Salary payout by NEFT: a debit against the salary expense head.",
        "distractor": "Salary advance recovery by NEFT: a credit against staff advances.",
    },
    {
        "topic": "transaction",
        "query": "Where is a GST challan payment booked?",
        "expected": "GST challan payment: a debit against the GST payable liability, not an expense.",
        "distractor": "GST late fee payment: a debit against expenses, since the fee is not recoverable.",
    },
    {
        "topic": "transaction",
        "query": "When a refund is issued to a customer, which side is it booked?",
        "expected": "Refund issued to a customer: a debit against sales returns, reducing revenue.",
        "distractor": "Advance received from a customer: a credit against customer advances, a liability.",
    },
    {
        "topic": "expense",
        "query": "Is input tax credit available on an office rent expense?",
        "expected": "Office rent: no input tax credit, the charge is outside GST.",
        "distractor": "Cloud hosting: input tax credit at 18% GST is available.",
    },
    {
        "topic": "expense",
        "query": "Is input tax credit available on a software subscription invoice?",
        "expected": "Software subscription expense: input tax credit at 18% GST is available.",
        "distractor": "Staff salary expense: no input tax credit, salaries are outside GST.",
    },
    {
        "topic": "expense",
        "query": "Can I claim input tax credit on diesel and fuel?",
        "expected": "Diesel and fuel expense: no input tax credit, the charge is outside GST.",
        "distractor": "Packaging material expense: input tax credit at 18% GST is available.",
    },
    {
        "topic": "expense",
        "query": "What is the GST treatment of professional fees?",
        "expected": "Professional fees expense: input tax credit at 18% GST is available.",
        "distractor": "Electricity bill expense: no input tax credit, the charge is outside GST.",
    },
    {
        "topic": "tds",
        "query": "What TDS applies to a 2,00,000 contractor payment under section 194C?",
        "expected": "Section 194C at 1% on 2,00,000: TDS 2,000, net paid 1,98,000.",
        "distractor": "Section 194C at 2% on 2,00,000 for a non-individual payee: TDS 4,000, net paid 1,96,000.",
    },
    {
        "topic": "tds",
        "query": "What is the section 194J TDS on 50,000 of professional fees?",
        "expected": "Section 194J at 10% on 50,000: TDS 5,000, net paid 45,000.",
        "distractor": "Section 194C at 2% on 50,000: TDS 1,000, net paid 49,000.",
    },
    {
        "topic": "tds",
        "query": "Does section 194Q TDS apply to goods purchased above the threshold?",
        "expected": "Section 194Q at 0.1% on purchases above the 50 lakh threshold: TDS is a tenth of a percent.",
        "distractor": "Section 194J at 10% on professional fees: TDS is a tenth of the payment.",
    },
]


# The generated half. A seed the training corpus never uses is the intent, but the
# generator's vocabulary is finite, so a different seed still produces some
# identical sentences. _generated() therefore also filters against the training
# corpus by text: a seed alone is not enough to keep the sets disjoint.
EVAL_SEED = 991_337
GENERATED_ROWS = 400
TRAIN_SEED = 20260101
TRAIN_RECORDS = 6000


def _generated(count: int) -> list[dict[str, str]]:
    """Curated-style rows drawn from the synthetic generator on a private seed."""
    import os
    import sys

    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(here, "..", "train"))
    sys.path.insert(0, os.path.join(here, "..", "..", "src"))
    try:
        import corpus
        from fno import synth
    except ImportError:  # pragma: no cover - only when run outside the repo
        return []

    # The training text, so anything that collides is dropped rather than
    # memorised: a seed alone does not make the two sets disjoint.
    training_text = {r["text"] for r in synth.generate(TRAIN_RECORDS, seed=TRAIN_SEED)}
    training_text |= {p["positive"] for p in corpus.build_pairs(
        list(synth.generate(TRAIN_RECORDS, seed=TRAIN_SEED)))}

    records = [r for r in synth.generate(count * 3, seed=EVAL_SEED)
               if r["text"] not in training_text]
    by_topic: dict[str, list] = {}
    for record in records:
        by_topic.setdefault(record["topic"], []).append(record)

    rows: list[dict[str, str]] = []
    for record in records:
        if len(rows) >= count:
            break
        # The distractor must not be training text either, or the comparison is
        # between a seen sentence and an unseen one.
        if record["text"] in training_text:
            continue
        siblings = [r for r in by_topic[record["topic"]]
                    if r["id"] != record["id"] and r["text"] not in training_text]
        if not siblings:
            continue
        rows.append({
            "topic": record["topic"],
            "query": corpus.query_for(record),
            "expected": record["text"],
            "distractor": siblings[len(rows) % len(siblings)]["text"],
        })
    return rows


def load(*, generated: int = GENERATED_ROWS) -> list[dict[str, Any]]:
    """The eval set, with a stable index so a report can point at a row.

    Curated rows first: they are the ones whose wording a person actually uses,
    and if the model cannot rank those the generated half is not interesting.
    """
    rows = list(EVAL_ROWS)
    if generated:
        rows.extend(_generated(generated))
    return [{"id": f"eval-{i:03d}", **row} for i, row in enumerate(rows)]


def topics(rows: list[dict[str, Any]] | None = None) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows if rows is not None else EVAL_ROWS:
        counts[row["topic"]] = counts.get(row["topic"], 0) + 1
    return counts
