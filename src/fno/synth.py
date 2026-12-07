"""FE-1.1: synthetic finance corpus (GST / tax / transactions).

The embedding model in KAN-264 must never see a real rupee of anyone's data.
This module is the only source of training text: it invents invoices,
payments, expenses and tax computations from fixed vocabularies and a seeded
PRNG, so two runs with the same seed produce byte-identical records and a run
with a different seed produces new ones.

Facts used (deliberately not parameterised, they are law, not tuning knobs):

* GST slabs: 0 / 5 / 12 / 18 / 28 %. Intra-state supplies split into CGST and
  SGST at half the slab; inter-state supplies take the whole slab as IGST.
  Exports are zero-rated, exempt goods are outside the slab table.
* New-regime income tax, FY 2025-26: nil up to 4L, then 5 / 10 / 15 / 20 / 25 %
  per 4L band, 30 % above 24L, standard deduction 75,000, section 87A rebate
  up to 60,000 for taxable income at or below 12L, health & education cess 4 %.
  Old regime is emitted without the 87A rebate.
* TDS: 194C 1 % / 2 %, 194J 10 %, 194Q 0.1 % above the 50L threshold.

Every record is ``{"id", "topic", "text", "meta"}``: ``text`` is what gets
embedded, ``meta`` carries the numbers so a downstream test can recompute them
instead of trusting the sentence.

No third-party imports, no network, no real data.
"""

from __future__ import annotations

import json
import random
from typing import Any, Iterable, Iterator

GST_SLABS = (0, 5, 12, 18, 28)
STANDARD_GST_RATE = 18

NEW_REGIME_BANDS = (
    (400_000, 0.00),
    (800_000, 0.05),
    (1_200_000, 0.10),
    (1_600_000, 0.15),
    (2_000_000, 0.20),
    (2_400_000, 0.25),
    (None, 0.30),
)
OLD_REGIME_BANDS = (
    (250_000, 0.00),
    (500_000, 0.05),
    (1_000_000, 0.20),
    (None, 0.30),
)
STANDARD_DEDUCTION = 75_000
REBATE_87A_LIMIT = 1_200_000
REBATE_87A_MAX = 60_000
CESS_RATE = 0.04

STATES = ("Maharashtra", "Karnataka", "Tamil Nadu", "Gujarat", "Delhi", "Telangana")
CITIES = {
    "Maharashtra": ("Pune", "Mumbai", "Nashik"),
    "Karnataka": ("Bengaluru", "Mysuru", "Mangaluru"),
    "Tamil Nadu": ("Chennai", "Coimbatore", "Madurai"),
    "Gujarat": ("Ahmedabad", "Surat", "Rajkot"),
    "Delhi": ("New Delhi", "Dwarka", "Rohini"),
    "Telangana": ("Hyderabad", "Warangal", "Nizamabad"),
}
# Fictional business names only. Nothing here resolves to a real GSTIN, PAN,
# bank account, phone number or person.
VENDORS = (
    "Sahyadri Traders",
    "Kaveri Textiles",
    "Nilgiri Hardware",
    "Bhavani Electricals",
    "Chandan Stationers",
    "Deccan Software Works",
    "Ganga Logistics",
    "Himalaya Packaging",
    "Indus Print House",
    "Jalaram Provisions",
)
ITEMS = (
    ("LED panel light 18W", 18),
    ("cotton bedsheet, king", 5),
    ("A4 copier paper ream", 12),
    ("laptop stand, aluminium", 18),
    ("packaged snacks carton", 12),
    ("industrial cable 2.5 sq mm", 18),
    ("office chair, mesh back", 18),
    ("printer toner cartridge", 18),
    ("steel water bottle 1L", 18),
    ("desktop monitor 24 inch", 28),
    ("solar inverter 3 kW", 12),
    ("paper carry bag bundle", 5),
)
SERVICES = (
    ("monthly accounting retainer", 18),
    ("freight and transport charges", 5),
    ("software subscription, annual", 18),
    ("advertising services", 18),
    ("works contract, civil repair", 18),
    ("security services", 18),
)
EXPENSE_KINDS = (
    ("office rent", "rent"),
    ("staff salary", "salary"),
    ("diesel and fuel", "fuel"),
    ("cloud hosting", "software"),
    ("electricity bill", "utilities"),
    ("professional fees", "professional"),
    ("packaging material", "consumables"),
)
PAY_MODES = ("UPI", "NEFT", "IMPS", "card", "cheque", "RTGS")
TXN_KINDS = (
    ("customer receipt", "in"),
    ("vendor payment", "out"),
    ("salary payout", "out"),
    ("GST challan payment", "out"),
    ("refund issued", "out"),
    ("advance received", "in"),
)


def inr(amount: float) -> str:
    """Indian digit grouping: 1234567.5 -> '12,34,567.50' (no rupee sign)."""
    negative = amount < 0
    rupees = f"{abs(amount):.2f}"
    whole, paise = rupees.split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups) + "," + tail
    out = f"{whole}.{paise}"
    return f"-{out}" if negative else out


def split_gst(amount: float, rate: int, *, inter_state: bool) -> dict[str, float]:
    """GST on a taxable value. Split only when the supply crosses a state line."""
    tax = round(amount * rate / 100, 2)
    if inter_state:
        return {"igst": tax, "cgst": 0.0, "sgst": 0.0, "total": round(amount + tax, 2)}
    return {
        "igst": 0.0,
        "cgst": round(tax / 2, 2),
        "sgst": round(tax / 2, 2),
        "total": round(amount + tax, 2),
    }


def slab_tax(taxable: float, bands=NEW_REGIME_BANDS) -> float:
    """Progressive tax before rebate and cess."""
    tax = 0.0
    lower = 0.0
    for ceiling, rate in bands:
        if ceiling is None or taxable <= ceiling:
            tax += max(taxable - lower, 0.0) * rate
            break
        tax += (ceiling - lower) * rate
        lower = ceiling
    return round(tax, 2)


def income_tax(gross: float, *, regime: str = "new") -> dict[str, float]:
    """Salary income to tax payable: standard deduction, 87A, cess."""
    taxable = max(gross - STANDARD_DEDUCTION, 0.0)
    bands = NEW_REGIME_BANDS if regime == "new" else OLD_REGIME_BANDS
    before_rebate = slab_tax(taxable, bands)
    rebate = 0.0
    if regime == "new" and taxable <= REBATE_87A_LIMIT:
        rebate = min(before_rebate, REBATE_87A_MAX)
    cess = round((before_rebate - rebate) * CESS_RATE, 2)
    return {
        "gross": round(gross, 2),
        "taxable": round(taxable, 2),
        "before_rebate": before_rebate,
        "rebate_87a": round(rebate, 2),
        "cess": cess,
        "payable": round(before_rebate - rebate + cess, 2),
    }


def _gst_invoice(rng: random.Random, seq: int) -> dict[str, Any]:
    state = rng.choice(STATES)
    city = rng.choice(CITIES[state])
    buyer_state = state if rng.random() < 0.65 else rng.choice(STATES)
    inter = buyer_state != state
    vendor = rng.choice(VENDORS)
    name, rate = rng.choice(ITEMS)
    qty = rng.randint(1, 40)
    value = round(rng.uniform(400, 90_000) * qty / 10, 2)
    tax = split_gst(value, rate, inter_state=inter)
    invoice_no = f"INV-{seq:05d}/{state[:2].upper()}"

    ifrate = "0% (exempt)" if rate == 0 else f"{rate}%"
    if inter:
        tax_text = f"IGST {ifrate} of ₹{inr(tax['igst'])}"
    else:
        tax_text = f"CGST {rate / 2}% of ₹{inr(tax['cgst'])} and SGST {rate / 2}% of ₹{inr(tax['sgst'])}"
    text = (
        f"Tax invoice {invoice_no} dated {rng.randint(1, 28):02d}-{rng.randint(1, 12):02d}-2025. "
        f"Supplier {vendor} in {city}, {state}; buyer in {buyer_state}. "
        f"{qty} x {name} at a taxable value of ₹{inr(value)}, HSN rate {ifrate}. "
        f"{'Inter-state' if inter else 'Intra-state'} supply, so {tax_text}. "
        f"Invoice total ₹{inr(tax['total'])}."
    )
    return {
        "id": f"gst-{seq:06d}",
        "topic": "gst_invoice",
        "text": text,
        "meta": {
            "invoice_no": invoice_no,
            "taxable_value": value,
            "rate": rate,
            "inter_state": inter,
            "igst": tax["igst"],
            "cgst": tax["cgst"],
            "sgst": tax["sgst"],
            "total": tax["total"],
        },
    }


def _gst_service(rng: random.Random, seq: int) -> dict[str, Any]:
    state = rng.choice(STATES)
    name, rate = rng.choice(SERVICES)
    value = round(rng.uniform(2_000, 250_000), 2)
    inter = rng.random() < 0.5
    tax = split_gst(value, rate, inter_state=inter)
    sac_note = "reverse charge applies, so the recipient pays the tax" if rng.random() < 0.15 else "tax charged on the invoice"
    text = (
        f"Service invoice for {name} worth ₹{inr(value)} raised in {state}. "
        f"Place of supply is {'outside' if inter else 'within'} the state, "
        f"{'IGST' if inter else 'CGST plus SGST'} at {rate}% totals ₹{inr(tax['igst'] or tax['cgst'] + tax['sgst'])}; "
        f"{sac_note}. Payable ₹{inr(tax['total'])}."
    )
    return {
        "id": f"gstsvc-{seq:06d}",
        "topic": "gst_service",
        "text": text,
        "meta": {
            "taxable_value": value,
            "rate": rate,
            "inter_state": inter,
            "igst": tax["igst"],
            "cgst": tax["cgst"],
            "sgst": tax["sgst"],
            "total": tax["total"],
        },
    }


def _income_tax(rng: random.Random, seq: int) -> dict[str, Any]:
    gross = round(rng.uniform(300_000, 4_000_000), -2)
    regime = "new" if rng.random() < 0.8 else "old"
    calc = income_tax(gross, regime=regime)
    text = (
        f"Salary income of ₹{inr(calc['gross'])} for FY 2025-26 under the {regime} regime. "
        f"After the ₹75,000 standard deduction the taxable income is ₹{inr(calc['taxable'])}. "
        f"Slab tax is ₹{inr(calc['before_rebate'])}"
        + (f", section 87A rebate ₹{inr(calc['rebate_87a'])}" if calc["rebate_87a"] else "")
        + f", cess ₹{inr(calc['cess'])}, total payable ₹{inr(calc['payable'])}."
    )
    return {
        "id": f"tax-{seq:06d}",
        "topic": "income_tax",
        "text": text,
        "meta": {"regime": regime, **calc},
    }


def _transaction(rng: random.Random, seq: int) -> dict[str, Any]:
    kind, direction = rng.choice(TXN_KINDS)
    mode = rng.choice(PAY_MODES)
    vendor = rng.choice(VENDORS)
    amount = round(rng.uniform(150, 400_000), 2)
    state = rng.choice(STATES)
    day = rng.randint(1, 28)
    month = rng.randint(1, 12)
    text = (
        f"{kind.capitalize()} of ₹{inr(amount)} on {day:02d}-{month:02d}-2025 by {mode}. "
        f"Counterparty {vendor}, {rng.choice(CITIES[state])}, {state}. "
        f"Direction {'credit' if direction == 'in' else 'debit'} against "
        f"{'receivables' if direction == 'in' else 'expenses'}; "
        f"UTR reference matches the bank statement line of the same value."
    )
    return {
        "id": f"txn-{seq:06d}",
        "topic": "transaction",
        "text": text,
        "meta": {"kind": kind, "direction": direction, "mode": mode, "amount": amount, "day": day, "month": month},
    }


def _expense(rng: random.Random, seq: int) -> dict[str, Any]:
    label, bucket = rng.choice(EXPENSE_KINDS)
    amount = round(rng.uniform(500, 120_000), 2)
    rate = STANDARD_GST_RATE if bucket in ("software", "professional", "consumables") else 0
    itc = round(amount * rate / 100, 2)
    text = (
        f"Expense booking for {label} of ₹{inr(amount)} in the {bucket} head. "
        + (f"Input tax credit of ₹{inr(itc)} is available at {rate}% GST. " if itc else "No input tax credit, the charge is outside GST. ")
        + f"Booked to the profit and loss account for the month."
    )
    return {
        "id": f"exp-{seq:06d}",
        "topic": "expense",
        "text": text,
        "meta": {"bucket": bucket, "amount": amount, "gst_rate": rate, "itc": itc},
    }


def _tds(rng: random.Random, seq: int) -> dict[str, Any]:
    section, rate = rng.choice((("194C", 1.0), ("194C", 2.0), ("194J", 10.0), ("194Q", 0.1)))
    base = round(rng.uniform(30_000, 2_000_000), 2)
    tds = round(base * rate / 100, 2)
    text = (
        f"TDS under section {section} at {rate}% on a payment of ₹{inr(base)}. "
        f"Tax deducted ₹{inr(tds)}, net paid to the vendor ₹{inr(round(base - tds, 2))}. "
        f"Challan deposited in the following month and reported in the quarterly return."
    )
    return {
        "id": f"tds-{seq:06d}",
        "topic": "tds",
        "text": text,
        "meta": {"section": section, "rate": rate, "base": base, "tds": tds},
    }


BUILDERS = (_gst_invoice, _gst_service, _income_tax, _transaction, _expense, _tds)


def generate(count: int, *, seed: int = 20260101) -> Iterator[dict[str, Any]]:
    """Yield ``count`` synthetic records, deterministic for a given seed."""
    rng = random.Random(seed)
    for i in range(count):
        builder = BUILDERS[i % len(BUILDERS)]
        yield builder(rng, i)


def to_jsonl(records: Iterable[dict[str, Any]]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in records)


if __name__ == "__main__":  # pragma: no cover - tiny smoke check
    import sys

    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    sample = list(generate(n))
    assert all(r["text"] and not r["text"].strip() != r["text"].strip() for r in sample)
    assert inr(1234567.5) == "12,34,567.50"
    assert slab_tax(1_000_000) == 40_000.0
    for record in sample[:2]:
        print(record["id"], "|", record["text"][:110])
    print(f"{len(sample)} synthetic records, seed-stable")
