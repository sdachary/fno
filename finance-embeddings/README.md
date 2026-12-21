# Finance Embeddings (KAN-269)

Synthetic Indian finance corpus for embedding model training and evaluation.

## Contents

- `eval/eval_set.py` — 21 curated + 400 generated QA pairs (seeded, reproducible)
- `eval/eval_rows.json` — Materialized generated rows (committed as data)
- `eval/run_eval.py` — Evaluation script
- `eval/eval_set.py` — Loads the combined eval set (curated + generated)

## Data

**All records are synthetic**: fictional vendors (Nilgiri Hardware, Deccan Software Works, etc.), amounts, dates, and identifiers. Generated from `fno.synth` with fixed seeds.

- No real GSTIN, PAN, Aadhaar, or personal data
- No real bank account numbers, UTRs, or phone numbers
- Reproducible via seeded PRNG (`TRAIN_SEED = 20260101`, `EVAL_SEED = 991337`)

## Topics

| Topic | Description |
|-------|-------------|
| `gst_invoice` | Intra/inter-state supplies, CGST/SGST/IGST calculations |
| `gst_service` | Place of supply, reverse charge, service classification |
| `income_tax` | Old/new regime, standard deduction, section 87A rebate |
| `transaction` | Ledger classification (receipts, payments, advances, refunds) |
| `expense` | Input tax credit eligibility by expense category |
| `tds` | Sections 194C, 194J, 194Q thresholds and rates |

## Usage

```bash
# Load eval set (curated + generated)
python -c "from finance_embeddings.eval.eval_set import load; rows = load(); print(len(rows))"

# Run evaluation (requires model artifacts)
python -m finance_embeddings.eval.run_eval
```

## Regenerating Generated Rows

```bash
# Requires fno.synth and corpus modules
python -c "from finance_embeddings.eval.eval_set import _generated; rows = _generated(400); print(len(rows))"
```

## License

MIT (same as parent repository)

## Related

- Parent project: [fno - Options Signals Research](../README.md)
- Corpus generation: `src/fno/synth.py`
- Training pipeline: `scripts/research_pipeline.py`