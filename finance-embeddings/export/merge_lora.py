"""Merge a saved LoRA adapter into its base weights, offline.

    python3 finance-embeddings/export/merge_lora.py \
        --checkpoint finance-embeddings/train/artifacts/checkpoint \
        --out finance-embeddings/train/artifacts/model

A Kaggle run that finishes training saves a PEFT checkpoint: the base weights
plus the adapter, under keys like
``encoder.layer.0.attention.self.query.lora_A.default.weight``. That is not a
sentence-transformers model - it cannot be loaded, exported to ONNX, or served.
The release path in the kernel merges it in memory with
``merge_and_unload()`` and pushes the merged weights, but that only happens
*after* the gate passes, and only inside the kernel.

So a run whose gate blocks leaves behind an adapter that nothing can load. The
training is the expensive part (five hours on a CPU kernel); losing it to a
merge step that could have been done offline is the whole problem this script
removes. It does the same arithmetic PEFT does, in one place, with no GPU and
no network:

    W_merged = W_base + (alpha / r) * B @ A

and writes a plain sentence-transformers directory that loads, exports to ONNX
and serves.

The scale factor is PEFT's ``lora_alpha / r``. It is read from the
checkpoint's own adapter config when one is present, and otherwise from the
LORA constants in the kernel, so this cannot silently disagree with the
training run.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

# The adapter shape the kernel trains (finance-embeddings/train/kernels/
# fe-train-lora.py). Used only when the checkpoint carries no adapter config.
DEFAULT_ALPHA = 32
DEFAULT_R = 16


def read_safetensors_header(path: str) -> dict:
    """The safetensors header: tensor name -> {dtype, shape, offsets}.

    Parsed by hand so this script needs nothing but the standard library to
    inspect a checkpoint; safetensors is only required to write the result.
    """
    import struct

    with open(path, "rb") as fh:
        (header_len,) = struct.unpack("<Q", fh.read(8))
        header = json.loads(fh.read(header_len))
    return {k: v for k, v in header.items() if k != "__metadata__"}


def adapter_scale(checkpoint_dir: str) -> tuple[float, str]:
    """(alpha / r, where it came from)."""
    config = os.path.join(checkpoint_dir, "adapter_config.json")
    if os.path.exists(config):
        with open(config, encoding="utf-8") as fh:
            data = json.load(fh)
        alpha = float(data.get("lora_alpha", DEFAULT_ALPHA))
        r = float(data.get("r", DEFAULT_R))
        return alpha / r, config
    return DEFAULT_ALPHA / DEFAULT_R, "kernel defaults (no adapter_config.json)"


def merge(checkpoint_dir: str, out_dir: str) -> dict:
    """Write a merged sentence-transformers directory and describe what it did."""
    import torch
    from safetensors.torch import load_file, save_file

    weights_path = os.path.join(checkpoint_dir, "model.safetensors")
    if not os.path.exists(weights_path):
        raise SystemExit(f"no model.safetensors in {checkpoint_dir}")

    state = load_file(weights_path)
    scale, source = adapter_scale(checkpoint_dir)

    # A PEFT checkpoint names the frozen original `<module>.base_layer.weight`
    # and the adapter `<module>.lora_A.default.weight` / `lora_B...`. The
    # merged model wants plain `<module>.weight`.
    modules: dict[str, dict[str, str]] = {}
    for key in state:
        if ".lora_A." in key:
            module = key.split(".lora_A.")[0]
            modules.setdefault(module, {})["A"] = key
        elif ".lora_B." in key:
            module = key.split(".lora_B.")[0]
            modules.setdefault(module, {})["B"] = key

    if not modules:
        raise SystemExit(
            f"{weights_path} has no LoRA tensors - is it already merged?"
        )

    merged_state: dict[str, torch.Tensor] = {}
    for key, tensor in state.items():
        if ".base_layer." in key:
            module = key.split(".base_layer.")[0]
            suffix = key.split(".base_layer.")[1]
            merged_state[f"{module}.{suffix}"] = tensor.clone()
        elif ".lora_A." in key or ".lora_B." in key:
            continue  # folded into the base weight below
        else:
            merged_state[key] = tensor.clone()

    for module, parts in sorted(modules.items()):
        if "A" not in parts or "B" not in parts:
            raise SystemExit(f"module {module} has only half an adapter")
        a = state[parts["A"]].float()
        b = state[parts["B"]].float()
        target = f"{module}.weight"
        if target not in merged_state:
            raise SystemExit(f"no base weight for {module}")
        # W <- W + (alpha / r) * B @ A
        delta = (b @ a) * scale
        merged_state[target] = merged_state[target].float() + delta

    os.makedirs(out_dir, exist_ok=True)
    save_file(
        {k: v.contiguous() for k, v in merged_state.items()},
        os.path.join(out_dir, "model.safetensors"),
        metadata={"format": "pt"},
    )

    # The sentence-transformers layout around the weights: the module
    # descriptors, the pooling config, the tokenizer.
    for name in ("modules.json", "config.json", "config_sentence_transformers.json",
                 "sentence_bert_config.json", "tokenizer.json", "tokenizer_config.json",
                 "special_tokens_map.json", "vocab.txt"):
        source_path = os.path.join(checkpoint_dir, name)
        if os.path.exists(source_path):
            shutil.copy2(source_path, os.path.join(out_dir, name))
    for name in ("1_Pooling", "2_Normalize"):
        source_dir = os.path.join(checkpoint_dir, name)
        if os.path.isdir(source_dir):
            shutil.copytree(source_dir, os.path.join(out_dir, name), dirs_exist_ok=True)

    return {
        "checkpoint": checkpoint_dir,
        "out": out_dir,
        "modules_merged": len(modules),
        "scale": scale,
        "scale_source": source,
        "tensors_in": len(state),
        "tensors_out": len(merged_state),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="merge a LoRA adapter into its base weights")
    parser.add_argument("--checkpoint", required=True, help="the adapter checkpoint directory")
    parser.add_argument("--out", required=True, help="merged model directory to write")
    args = parser.parse_args(argv)

    report = merge(args.checkpoint, args.out)
    print(json.dumps(report, indent=2, sort_keys=True))

    # Prove it loads as a plain model and encodes, not just that the arithmetic
    # ran: a merged file that does not load is not a release.
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(args.out)
    vectors = model.encode(["a GST invoice query", "an unrelated sentence"],
                            normalize_embeddings=True)
    if len(vectors) != 2 or len(vectors[0]) != 384:
        print(f"merged model did not encode as expected: {vectors.shape}",
              file=sys.stderr)
        return 1
    print("merged model loads and encodes:",
          vectors.shape, "norm", float((vectors[0] ** 2).sum() ** 0.5))
    return 0


if __name__ == "__main__":
    sys.exit(main())
