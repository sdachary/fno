"""FE-1.2 corpus: synthetic records -> retrieval pairs for the embedding model.

``src/fno/synth.py`` (KAN-267) produces the records. An embedding model is
trained on (query, positive, hard negative) triples, so this turns each record
into a question a person would actually type and pairs it with the record text
as the positive. The hard negative is a *different record of the same topic*:
same vocabulary, different rupees, so the model has to learn the numbers
instead of the topic keyword.

Deterministic: same seed, same file, byte for byte.

    PYTHONPATH=src python3 finance-embeddings/train/corpus.py --out /tmp/fe-corpus
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys

try:  # in the repo
    from fno import synth
except ImportError:  # inside the Kaggle kernel, synth.py is copied alongside
    import synth  # type: ignore

# Bump only when the record shape, query builder or split logic changes.
GENERATOR_VERSION = "fe-corpus-v1"


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def query_for(record: dict) -> str:
    """A natural-language question whose answer is ``record['text']``."""
    meta = record["meta"]
    topic = record["topic"]
    if topic == "gst_invoice":
        kind = "an inter-state" if meta["inter_state"] else "an intra-state"
        return (
            f"What is the GST and invoice total on {kind} supply of "
            f"₹{synth.inr(meta['taxable_value'])} at {meta['rate']}%?"
        )
    if topic == "gst_service":
        kind = "IGST" if meta["inter_state"] else "CGST and SGST"
        return (
            f"How much {kind} applies at {meta['rate']}% on a service invoice "
            f"of ₹{synth.inr(meta['taxable_value'])}?"
        )
    if topic == "income_tax":
        return (
            f"What is the income tax on a ₹{synth.inr(meta['gross'])} salary "
            f"under the {meta['regime']} regime for FY 2025-26?"
        )
    if topic == "transaction":
        return (
            f"Which ledger head does a {meta['kind']} of ₹{synth.inr(meta['amount'])} "
            f"paid by {meta['mode']} belong to?"
        )
    if topic == "expense":
        return (
            f"Is input tax credit available on a ₹{synth.inr(meta['amount'])} "
            f"{meta['bucket']} expense?"
        )
    if topic == "tds":
        return (
            f"How much TDS applies under section {meta['section']} on a "
            f"₹{synth.inr(meta['base'])} payment?"
        )
    raise ValueError(f"no query builder for topic {topic!r}")


def build_pairs(records: list[dict], *, seed: int = 7) -> list[dict[str, str]]:
    """One triple per record; the negative is a same-topic sibling."""
    rng = random.Random(seed)
    by_topic: dict[str, list[dict]] = {}
    for record in records:
        by_topic.setdefault(record["topic"], []).append(record)

    pairs = []
    for record in records:
        pool = by_topic[record["topic"]]
        if len(pool) < 2:
            continue
        idx = rng.randrange(len(pool))
        if pool[idx] is record:
            idx = (idx + 1) % len(pool)
        pairs.append({
            "query": query_for(record),
            "positive": record["text"],
            "negative": pool[idx]["text"],
            "topic": record["topic"],
        })
    return pairs


def write_corpus(*, out_dir: str, count: int = 50_000, seed: int = 20260101,
                 valid_fraction: float = 0.1) -> dict:
    records = list(synth.generate(count, seed=seed))
    pairs = build_pairs(records, seed=seed)
    cut = int(len(pairs) * (1 - valid_fraction))
    train, valid = pairs[:cut], pairs[cut:]

    os.makedirs(out_dir, exist_ok=True)
    for name, rows in (("train.jsonl", train), ("valid.jsonl", valid)):
        with open(os.path.join(out_dir, name), "w", encoding="utf-8") as fh:
            fh.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    stats = {
        "records": len(records),
        "pairs": len(pairs),
        "train": len(train),
        "valid": len(valid),
        "by_topic": dict(sorted(by_topic_counts(pairs).items())),
        "seed": seed,
        "valid_fraction": valid_fraction,
    }
    with open(os.path.join(out_dir, "corpus_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
        fh.write("\n")

    # KAN-299: a deterministic manifest proves what was generated and from
    # where. No timestamp: the same seed must reproduce it byte for byte.
    manifest = {
        "schema_version": 1,
        "generator_version": GENERATOR_VERSION,
        "source": "fno.synth.generate",
        "synthetic_only": True,
        "seed": seed,
        "valid_fraction": valid_fraction,
        "records": stats["records"],
        "pairs": stats["pairs"],
        "train": stats["train"],
        "valid": stats["valid"],
        "by_topic": stats["by_topic"],
        "files": {
            name: {
                "rows": len(rows),
                "sha256": _sha256(os.path.join(out_dir, name)),
            }
            for name, rows in (("train.jsonl", train), ("valid.jsonl", valid))
        },
        "provenance": "finance-embeddings/train/PROVENANCE.md",
    }
    with open(os.path.join(out_dir, "corpus.manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return stats


def by_topic_counts(pairs: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for pair in pairs:
        counts[pair["topic"]] = counts.get(pair["topic"], 0) + 1
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="build the FE-1.2 retrieval corpus")
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--count", type=int, default=50_000)
    parser.add_argument("--seed", type=int, default=20260101)
    args = parser.parse_args(argv)
    stats = write_corpus(out_dir=args.out, count=args.count, seed=args.seed)
    print(json.dumps(stats, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
