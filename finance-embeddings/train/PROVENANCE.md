# Provenance: synthetic-only finance corpus (KAN-299)

This corpus contains **no real user data**. Every row is invented by
`src/fno/synth.py` from fixed vocabularies and a seeded PRNG. Nothing is read
from a database, a broker, an invoice PDF, a browser, or an API.

## What generates it

`corpus.py` calls `fno.synth.generate(count, seed)` and converts each record
into a `(query, positive, negative)` triple. The negative is another record of
the same topic, so the task cannot be solved by topic keywords alone.

The generator's facts are law/config, not observations: GST slabs, FY 2025-26
income-tax bands and TDS rates. Its names, places, invoice numbers and amounts
come from small fictional vocabularies. `tests/test_synth.py` asserts the
generated records contain no GSTIN, PAN, account-number, email or phone shape.

## What the manifest proves

`corpus.manifest.json` is written beside `train.jsonl` and `valid.jsonl`. It
records:

- `generator_version` and the exact source function;
- `seed`, `valid_fraction`, record/pair counts and per-topic distribution;
- row counts and SHA-256 hashes of both JSONL files;
- a pointer back to this note.

No timestamp is stored: the same seed reproduces every byte, including the
manifest. To verify a generated corpus:

```bash
PYTHONPATH=src python3 finance-embeddings/train/corpus.py --out /tmp/fe-corpus
python3 - <<'PY'
import hashlib, json, pathlib
root = pathlib.Path('/tmp/fe-corpus')
m = json.loads((root / 'corpus.manifest.json').read_text())
for name, meta in m['files'].items():
    actual = hashlib.sha256((root / name).read_bytes()).hexdigest()
    assert actual == meta['sha256'], name
print(m['records'], m['pairs'], m['by_topic'])
PY
```

## Boundaries

The model is trained only on this corpus and evaluated on the separate held-out
rows in `finance-embeddings/eval/eval_rows.json`, which use a different seed and
never collide with training text. Inference never sends text to a paid service;
it runs ONNX on CPU and logs only a hashed user id plus a text count.
