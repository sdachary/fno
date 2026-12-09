"""Export the fine-tuned model to ONNX and prove the graph matches PyTorch.

    python3 finance-embeddings/export/to_onnx.py \
        --model finance-embeddings/train/artifacts/model \
        --out finance-embeddings/export/dist

PyTorch weights never ship (model-theft guardrail in KAN-269): the release asset
is `model.onnx` + `tokenizer.json`. The parity check is part of the script rather
than a note in the docs, because an export that silently changes the numbers is
worse than no export.

The graph outputs the **sentence embedding**, not `last_hidden_state`: pooling and
L2 normalisation are baked in, matching `SentenceTransformer.encode()`. Exporting
the raw transformer instead pushes the pooling decision onto every consumer, and
this model pools with CLS (its `1_Pooling/config.json` says `"pooling_mode":
"cls"`), so a consumer that mean-pools - as the first version of this file did -
gets a different vector from the same weights. One graph, one answer.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

BASE_MODEL = "BAAI/bge-small-en-v1.5"
PARITY_TOLERANCE = 1e-4
PARITY_SAMPLES = 50


def pooling_mode(model_dir: str) -> str:
    """The pooling this checkpoint was trained with, read from its own config."""
    path = os.path.join(model_dir, "1_Pooling", "config.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            config = json.load(fh)
        mode = config.get("pooling_mode")
        if mode:
            return mode
        # Older checkpoints spell it as booleans.
        for name, value in (("cls", "pooling_mode_cls_token"),
                            ("mean", "pooling_mode_mean_tokens")):
            if config.get(value):
                return name
    return "cls"


def export(model_dir: str, out_dir: str, *, opset: int = 18) -> str:
    """Write model.onnx (sentence embeddings) + tokenizer and return the onnx path."""
    import torch
    import torch.nn.functional as F
    from sentence_transformers import SentenceTransformer
    from transformers import AutoTokenizer

    os.makedirs(out_dir, exist_ok=True)
    model = SentenceTransformer(model_dir)
    transformer = model[0].auto_model
    transformer.eval()
    mode = pooling_mode(model_dir)

    class _SentenceEncoder(torch.nn.Module):
        """Transformer + the checkpoint's pooling + L2 normalise, as one graph."""

        def __init__(self, inner, mode: str):
            super().__init__()
            self.inner = inner
            self.mode = mode

        def forward(self, input_ids, attention_mask, token_type_ids):
            hidden = self.inner(input_ids=input_ids, attention_mask=attention_mask,
                                token_type_ids=token_type_ids).last_hidden_state
            if self.mode == "cls":
                pooled = hidden[:, 0, :]
            elif self.mode == "mean":
                mask = attention_mask[..., None].to(hidden.dtype)
                pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-9)
            else:
                raise ValueError(f"unsupported pooling mode {self.mode!r}")
            return F.normalize(pooled, p=2, dim=-1)

    tokenizer = AutoTokenizer.from_pretrained(model_dir)
    tokenizer.save_pretrained(out_dir)

    sample = tokenizer(["probe sentence for the export graph"],
                       padding="max_length", truncation=True, max_length=32,
                       return_tensors="pt")
    wrapped = _SentenceEncoder(transformer, mode).eval()
    inputs = (sample["input_ids"], sample["attention_mask"],
              sample.get("token_type_ids", torch.zeros_like(sample["input_ids"])))

    onnx_path = os.path.join(out_dir, "model.onnx")
    with torch.no_grad():
        torch.onnx.export(
            wrapped,
            inputs,
            onnx_path,
            input_names=["input_ids", "attention_mask", "token_type_ids"],
            output_names=["sentence_embedding"],
            dynamic_axes={"input_ids": {0: "batch", 1: "sequence"},
                          "attention_mask": {0: "batch", 1: "sequence"},
                          "token_type_ids": {0: "batch", 1: "sequence"},
                          "sentence_embedding": {0: "batch"}},
            opset_version=opset,
            do_constant_folding=True,
            # One file, not a .onnx beside a .onnx.data: the release asset must be
            # a single uploadable artifact. The weights are ~127 MB, well inside
            # protobuf's 2 GB limit.
            external_data=False,
        )
    return onnx_path


def check_graph(onnx_path: str) -> None:
    """Raise if onnx.checker rejects the file."""
    import onnx

    onnx.checker.check_model(onnx.load(onnx_path))


def embed_onnx(onnx_path: str, tokenizer, texts: list[str]):
    """Run the exported graph: same pooling it bakes in, no extra reduction."""
    import numpy as np
    import onnxruntime as ort

    session = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
    feed_names = {i.name for i in session.get_inputs()}
    batch = tokenizer(texts, padding=True, truncation=True, max_length=256,
                      return_tensors="np")
    feed = {k: v for k, v in batch.items() if k in feed_names}
    if "token_type_ids" in feed_names and "token_type_ids" not in feed:
        feed["token_type_ids"] = np.zeros_like(batch["input_ids"])
    vectors = session.run(None, feed)[0]
    denom = np.clip(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9, None)
    return vectors / denom


def parity(model_dir: str, onnx_path: str, *, samples: int = PARITY_SAMPLES) -> dict:
    """Cosine agreement between torch and onnx on real corpus text."""
    import numpy as np
    from sentence_transformers import SentenceTransformer
    from transformers import AutoTokenizer

    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
    from fno import synth

    texts = [r["text"] for r in synth.generate(samples, seed=4242)]

    model = SentenceTransformer(model_dir)
    torch_vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)

    tokenizer = AutoTokenizer.from_pretrained(os.path.dirname(onnx_path))
    onnx_vectors = embed_onnx(onnx_path, tokenizer, texts)

    cosines = [
        float(np.dot(a, b) / ((np.linalg.norm(a) * np.linalg.norm(b)) or 1.0))
        for a, b in zip(torch_vectors, onnx_vectors)
    ]
    worst = min(cosines)
    return {
        "samples": len(cosines),
        "worst_cosine": worst,
        "mean_cosine": sum(cosines) / len(cosines),
        "tolerance": PARITY_TOLERANCE,
        "ok": worst >= 1.0 - PARITY_TOLERANCE,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="export the finance embedding model to ONNX")
    parser.add_argument("--model", required=True, help="fine-tuned sentence-transformers dir")
    parser.add_argument("--out", required=True, help="output dir for model.onnx + tokenizer")
    parser.add_argument("--opset", type=int, default=18)
    parser.add_argument("--skip-parity", action="store_true")
    args = parser.parse_args(argv)

    onnx_path = export(args.model, args.out, opset=args.opset)
    print("wrote", onnx_path)
    check_graph(onnx_path)
    print("onnx.checker: ok")

    if args.skip_parity:
        return 0
    report = parity(args.model, onnx_path)
    print(json.dumps(report, indent=2, sort_keys=True))
    with open(os.path.join(args.out, "parity.json"), "w") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
    if not report["ok"]:
        print(f"BLOCKED: worst cosine {report['worst_cosine']:.6f} is outside "
              f"{PARITY_TOLERANCE}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
