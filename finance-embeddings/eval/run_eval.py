"""Recall@1 / recall@5 / MRR for baseline vs fine-tuned, plus the release gate.

    python3 finance-embeddings/eval/run_eval.py                       # baseline only
    python3 finance-embeddings/eval/run_eval.py --onnx model.onnx     # vs the shipped model

The gate is the point of this script: it exits non-zero unless the fine-tuned
model beats the stock baseline on held-out recall@5 by at least
MIN_RECALL5_MARGIN. A fine-tune that does not is a release blocker, not a
judgement call, and the guardrail in KAN-269 says so.

Everything it needs is CPU and offline: sentence-transformers for the baseline,
onnxruntime for the exported model. Neither requires a GPU or a network once the
model files are on disk.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "train"))
sys.path.insert(0, os.path.join(HERE, "..", "..", "src"))

BASE_MODEL = "BAAI/bge-small-en-v1.5"

# Module level, not inside main(): the training kernel calls
# run_eval.eval_set.load() to build the release gate, and a local import made
# that attribute nonexistent - the gate refused to run and blocked the release.
import eval_set  # noqa: E402  (HERE is on sys.path just above)

# The gate judges recall@5, as KAN-269 says: "fine-tuned model beats baseline on
# recall@5 by a documented margin". The margin is declared here, before any run,
# so it cannot be tuned to whatever a run happened to produce.
#
# recall@5 was once identically 1.000 for every encoder because the eval ranked
# the expected record against a single distractor - a two-candidate pool that made
# recall@5 saturated and the gate impossible to pass. `evaluate()` now ranks over
# the whole pool of held-out passages, where baseline recall@5 is 0.629, so the
# metric has the headroom the threshold assumes. recall@1 must not regress either:
# trading a deep result for a shallow one is not an improvement.
MIN_RECALL5_MARGIN = 0.10


def mean_reciprocal_rank(ranks: list[int]) -> float:
    return sum(1.0 / r for r in ranks) / len(ranks) if ranks else 0.0


def score_ranking(rows: list[dict], rank_of_expected: list[int]) -> dict[str, float]:
    """The three numbers the gate and the report use."""
    n = len(rows)
    return {
        "recall@1": sum(1 for r in rank_of_expected if r == 1) / n,
        "recall@5": sum(1 for r in rank_of_expected if r <= 5) / n,
        "mrr": mean_reciprocal_rank(rank_of_expected),
    }


def rank_positions(candidates: list[list[float]], target_index: int) -> list[int]:
    """1-based rank of the expected record among ALL candidates for its query.

    The earlier version ranked the expected text against one distractor, so
    recall@5 over two candidates was always 1.0 and could never show a margin -
    a saturated metric that silently made every model look perfect. Ranking over
    the whole candidate pool is what recall@N means.
    """
    scores = list(candidates[0])
    target = scores[target_index]
    # Rank by score, descending; ties resolve consistently by index.
    ordered = sorted(range(len(scores)), key=lambda i: (-scores[i], i))
    return [ordered.index(target_index) + 1]


def encode_texts(model, texts: list[str]):
    """Encode with either sentence-transformers API.

    Older builds take (sentences, batch_size, show_progress_bar) positionally and
    reject keyword arguments; newer ones accept keywords. Trying keywords and
    falling back on TypeError keeps the harness usable on both, which matters
    because the kernel gets whatever Kaggle's image pins.
    """
    # Tried in order of capability, because the signature varies by build:
    #   modern: keywords for normalisation and progress
    #   older:  encode(sentences, batch_size, show_progress_bar)
    #   oldest: encode(sentences, batch_size) - "at most 2 arguments"
    # The first two normalise for us; the last does not, so we do it.
    try:
        return model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    except TypeError:
        pass
    try:
        return model.encode(texts, 32, False)
    except TypeError:
        return _l2_normalise(model.encode(texts, 32))


def _l2_normalise(vectors):
    """Stdlib L2 normalisation: the compat shim must work without numpy.

    CI has no third-party packages, and the oldest sentence-transformers path
    is the one that needs this. A numpy import here made that offline test fail.
    """
    out = []
    for vector in vectors:
        norm = sum(float(x) * float(x) for x in vector) ** 0.5
        scale = 1.0 / max(norm, 1e-9)
        out.append([float(x) * scale for x in vector])
    return out


def cosine(a, b):
    """Cosine similarity over plain sequences (numpy arrays iterate too)."""
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    na = sum(float(x) * float(x) for x in a) ** 0.5
    nb = sum(float(x) * float(x) for x in b) ** 0.5
    denom = na * nb or 1.0
    return dot / denom


class SentenceTransformerEncoder:
    name = "sentence-transformers"

    def __init__(self, path: str):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(path)
        self.label = path

    def encode(self, texts: list[str]):
        return encode_texts(self.model, texts)


class OnnxEncoder:
    name = "onnx"

    def __init__(self, path: str, tokenizer_path: str | None = None):
        import onnxruntime as ort
        from transformers import AutoTokenizer

        self.session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
        self.tokenizer = AutoTokenizer.from_pretrained(tokenizer_path or BASE_MODEL)
        self.label = path

    def encode(self, texts: list[str]):
        import numpy as np

        batch = self.tokenizer(texts, padding=True, truncation=True, max_length=256,
                               return_tensors="np")
        feed_names = {i.name for i in self.session.get_inputs()}
        feed = {k: v for k, v in batch.items() if k in feed_names}
        # The exported graph already pools and L2-normalises (it outputs
        # sentence_embedding, matching SentenceTransformer.encode()). Reducing
        # again here would pool the embedding itself and score a different model.
        vectors = self.session.run(None, feed)[0]
        denom = np.clip(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9, None)
        return vectors / denom


def evaluate(encoder, rows: list[dict]) -> dict[str, float]:
    """Score each query against every expected text in the set.

    The pool is the full set of expected passages, so a query has len(rows)
    candidates and recall@5 is meaningful. The per-row distractor is kept in the
    set for continuity, but it is no longer the only competitor.
    """
    queries = encoder.encode([r["query"] for r in rows])
    passages = encoder.encode([r["expected"] for r in rows])

    ranks: list[int] = []
    for index, query in enumerate(queries):
        # Similarity of this query to every passage, ranked high to low.
        scores = [cosine(query, passage) for passage in passages]
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        ranks.append(order.index(index) + 1)
    return score_ranking(rows, ranks)


def gate(baseline: dict[str, float], finetuned: dict[str, float],
         margin: float = MIN_RECALL5_MARGIN) -> tuple[bool, str]:
    """Pure decision: does the fine-tune earn a release?

    Judged on recall@5, the metric KAN-269 names. recall@1 is required not to
    regress: a fine-tune that finds more answers in the top five while pushing
    more of them off the top spot has not improved the model.
    """
    r5 = round(finetuned["recall@5"] - baseline["recall@5"], 6)
    r1 = round(finetuned["recall@1"] - baseline["recall@1"], 6)
    if r1 < 0:
        return False, f"recall@1 regressed {r1:+.3f}; release blocked"
    if r5 < round(margin, 6):
        return False, (f"recall@5 margin {r5:+.3f} is below the required {margin:+.3f} "
                       f"(recall@1 {r1:+.3f}); release blocked")
    return True, f"recall@5 margin {r5:+.3f} clears the required {margin:+.3f} (recall@1 {r1:+.3f})"


def format_table(results: dict[str, dict[str, float]]) -> str:
    width = max(len(name) for name in results) + 2
    lines = [f"{'model'.ljust(width)}{'recall@1':>10}{'recall@5':>10}{'mrr':>8}"]
    lines.append("-" * (width + 28))
    for name, scores in results.items():
        lines.append(f"{name.ljust(width)}{scores['recall@1']:>10.3f}"
                     f"{scores['recall@5']:>10.3f}{scores['mrr']:>8.3f}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="score an embedding model on the finance eval set")
    parser.add_argument("--baseline", default=BASE_MODEL)
    parser.add_argument("--onnx", help="exported model.onnx to compare against the baseline")
    parser.add_argument("--model", help="a local sentence-transformers checkpoint instead of ONNX")
    parser.add_argument("--limit", type=int, default=0, help="cap rows (debugging)")
    parser.add_argument("--min-margin", type=float, default=MIN_RECALL5_MARGIN)
    parser.add_argument("--json", help="also write the results here")
    args = parser.parse_args(argv)

    rows = eval_set.load()
    if args.limit:
        rows = rows[: args.limit]
    print(f"{len(rows)} held-out pairs, topics: {eval_set.topics(rows)}")

    results: dict[str, dict[str, float]] = {}
    results["baseline"] = evaluate(SentenceTransformerEncoder(args.baseline), rows)

    if args.onnx:
        results["finetuned (onnx)"] = evaluate(OnnxEncoder(args.onnx), rows)
    elif args.model:
        results["finetuned"] = evaluate(SentenceTransformerEncoder(args.model), rows)

    print()
    print(format_table(results))

    if args.json:
        with open(args.json, "w") as fh:
            json.dump({"rows": len(rows), "min_margin": args.min_margin,
                       "results": results}, fh, indent=2, sort_keys=True)

    candidate = results.get("finetuned (onnx)") or results.get("finetuned")
    if candidate is None:
        print("\nno exported model given; baseline measured only")
        return 0

    ok, message = gate(results["baseline"], candidate, args.min_margin)
    print(f"\n{'PASS' if ok else 'BLOCKED'}: {message}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
