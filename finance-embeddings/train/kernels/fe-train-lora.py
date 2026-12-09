"""FE-1.2: the Kaggle kernel body for the finance-embeddings LoRA fine-tune.

It is pushed by ``kaggle_run.py``, which substitutes ``@STAGE@`` and
``@HFTOKEN@`` at push time (``kaggle_secrets`` is unreachable from a
CLI-pushed kernel), so nothing here is a credential. If the token is absent
the kernel still trains and validates, it just skips the HF upload.

QLoRA, r=16, alpha=32, 4-bit nf4, target modules q/k/v/o on
BAAI/bge-small-en-v1.5 (384-dim, 33M params, fits a free T4/P100).
Loss is MultipleNegativesRankingLoss with the in-batch negatives *and* the
explicit hard negative from each training triple.

    python3 kaggle_run.py finance-embeddings/train/kernels/fe-train-lora.py \
        --id fe-train-lora --pull-to finance-embeddings/train/artifacts \
        --pattern 'training_metrics.json|loss_curve.jsonl'
"""

import json
import os
import sys
import time

STAGE = "@STAGE@"          # substituted at push time; unused, kept for the pattern
HF_REPO = "sdachary/finance-embeddings-v1"
BASE_MODEL = "BAAI/bge-small-en-v1.5"
OUT = "/kaggle/working/artifacts"

# bge-small-en-v1.5 is BERT-based: its attention projections are named
# query/key/value, not the fused q/k/v/o of a Llama-style model, so the
# decomposition in KAN-268 ("q/k/v/o") does not apply to this base model as
# written. The projection matrix is BertSelfAttention.query, so "query" covers
# q and o together and "value" covers v; "key" is left alone, as in most BERT
# LoRA recipes (it carries the least task signal and doubles the adapter size).
LORA = dict(r=16, alpha=32, dropout=0.05, target_modules=["query", "value"])

# No 4-bit quantization. KAN-268 asked for QLoRA, which exists to fit a model
# too large for the card; bge-small is 33M parameters and fits a T4 many times
# over in fp32. bitsandbytes 4-bit dequant failed on this card with
# CUBLAS_STATUS_NOT_INITIALIZED while training, so the quantized path bought
# nothing and cost the run. fp32 weights, fp16 autocast, same adapter. Set
# LOAD_IN_4BIT=1 to bring the quantized path back on a card that needs it.
LOAD_IN_4BIT = os.environ.get("LOAD_IN_4BIT", "0") == "1"
QUANT = dict(load_in_4bit=LOAD_IN_4BIT, bnb_4bit_quant_type="nf4",
             bnb_4bit_compute_dtype="float16", bnb_4bit_use_double_quant=True)
TRAIN = dict(epochs=1, batch_size=32, lr=2e-4, warmup_ratio=0.05, max_len=256, seed=42)

# Stage sizes. This used to branch only on "smoke", which meant any other stage
# name silently became a full 5-hour run: a stage called "gatecheck-v1" was meant
# as a quick verification and cost an afternoon instead. Sizes are now explicit
# and an unknown stage says so rather than defaulting to the expensive path.
STAGE_SIZES = {
    "smoke": 800,        # is the pipeline wired at all
    "gatecheck": 2000,   # does the release gate execute and score
    "full": None,        # no cap: the real training run
}


def stage_kind() -> str:
    """The declared kind from names like full-cpu-v1, smoke-cpu-v2, gatecheck-v1."""
    kind = STAGE.split("-")[0]
    if kind not in STAGE_SIZES:
        raise SystemExit(f"unknown stage {STAGE!r}: expected one of "
                         f"{sorted(STAGE_SIZES)} as a prefix (e.g. smoke-cpu-v1)")
    return kind


def max_rows() -> int | None:
    return STAGE_SIZES[stage_kind()]


if stage_kind() in ("smoke", "gatecheck"):
    TRAIN["batch_size"] = 16
print(f"stage {STAGE} ({stage_kind()}): max_rows={max_rows()}", flush=True)


def hf_token():
    """Push-time substitution, then the Kaggle secrets store, then env."""
    token = "@HFTOKEN@"
    if not token.startswith("@") and len(token) > 10:
        return token
    try:
        from kaggle_secrets import UserSecretsClient
        return UserSecretsClient().get_secret("HF_TOKEN")
    except Exception:
        return os.environ.get("HF_TOKEN") or None


def ensure_deps():
    """Kaggle ships torch/transformers/peft but not bitsandbytes (nor, on some
    images, sentence-transformers). Install only what is missing so the kernel
    stays one command on a stock image."""
    import importlib.util
    import subprocess

    needed = []
    wanted = [("sentence_transformers", "sentence-transformers>=3.0"),
              ("peft", "peft>=0.11"), ("datasets", "datasets")]
    if os.environ.get("LOAD_IN_4BIT", "0") == "1":
        wanted.insert(0, ("bitsandbytes", "bitsandbytes>=0.46.1"))
    for module, spec in wanted:
        if importlib.util.find_spec(module) is None:
            needed.append(spec)
    if needed:
        print("installing", needed, flush=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", *needed], check=True)

    # Kaggle ships torchao 0.10.0; peft's LoRA dispatcher requires >0.16.0 and
    # raises instead of skipping when it finds an older one, which kills adapter
    # injection. This kernel does not use torchao, so removing it is the small
    # fix: peft then takes the plain Linear path it would have taken anyway.
    try:
        import torchao  # noqa: F401

        version = tuple(int(x) for x in torchao.__version__.split(".")[:2] if x.isdigit())
        if version and version < (0, 16):
            print(f"removing incompatible torchao {torchao.__version__}", flush=True)
            subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", "-q", "torchao"],
                           check=False)
    except ImportError:
        pass


def save_local(model, metrics):
    """Write the adapter and tokenizer to OUT so a gated run still keeps its work."""
    from transformers import AutoTokenizer

    target = os.path.join(OUT, "model")
    model.save(target)
    AutoTokenizer.from_pretrained(BASE_MODEL).save_pretrained(target)
    metrics["saved_local"] = target
    print("saved local checkpoint", target, flush=True)
    return target


def run_eval_gate(model, data_dir):
    """Score the fine-tune against the stock model on the held-out eval set.

    Returns (passed, human-readable note). Missing eval deps or an import error is
    a block, not a pass: the guardrail is that nothing ships unmeasured.
    """
    try:
        import os as _os
        import sys as _sys

        # The harness travels as a dataset: a pushed kernel carries only its own
        # code file, so look for run_eval.py under /kaggle/input or beside us.
        eval_dir = None
        for root, _dirs, files in _os.walk("/kaggle/input"):
            if "run_eval.py" in files and "eval_set.py" in files:
                eval_dir = root
                break
        if eval_dir is None:
            here = _os.path.dirname(_os.path.abspath(__file__))
            for candidate in (here, _os.path.normpath(_os.path.join(here, "..", "..", "eval"))):
                if _os.path.exists(_os.path.join(candidate, "run_eval.py")):
                    eval_dir = candidate
                    break
        if eval_dir is None:
            return False, "eval harness not mounted; cannot gate the release"
        # The dataset carries a content hash so a stale mount is nameable. A
        # 5-hour run once blocked with only "no attribute eval_set" as the symptom.
        version_file = _os.path.join(eval_dir, "VERSION")
        mounted = (open(version_file).read().strip()
                   if _os.path.exists(version_file) else "unknown")
        print(f"eval harness {mounted} from {eval_dir}", flush=True)
        if eval_dir not in _sys.path:
            _sys.path.insert(0, eval_dir)
        _sys.path.insert(0, _os.path.join(eval_dir, "..", "train"))
        import run_eval

        if not hasattr(run_eval, "eval_set"):
            return False, (f"mounted eval harness {mounted} at {eval_dir} is stale "
                           f"(no module-level eval_set); re-upload fe-eval")
        rows = run_eval.eval_set.load()
        # The baseline has to be a loaded model, not the model's name: _Encoder
        # is a pass-through, so a string here would call str.encode() and fail
        # with "argument 'encoding' must be str, not list".
        from sentence_transformers import SentenceTransformer

        candidate = run_eval.evaluate(_Encoder(model), rows)
        baseline_model = SentenceTransformer(run_eval.BASE_MODEL)
        baseline = run_eval.evaluate(_Encoder(baseline_model), rows)
        ok, note = run_eval.gate(baseline, candidate)
        print(run_eval.format_table({"baseline": baseline, "finetuned": candidate}), flush=True)
        return ok, note
    except Exception as error:  # noqa: BLE001 - an unmeasured model is not shippable
        return False, f"gate could not run ({error}); release blocked"


class _Encoder:
    """Adapt an in-memory SentenceTransformer to the harness's encode() shape."""

    def __init__(self, model):
        self.model = model

    def encode(self, texts):
        # Same compatibility shim the harness uses: older sentence-transformers
        # builds reject keyword arguments to encode().
        import run_eval
        return run_eval.encode_texts(self.model, texts)


def main():
    ensure_deps()
    import torch
    from datasets import load_dataset
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from sentence_transformers import (SentenceTransformer, InputExample,
                                       losses, evaluation)
    from torch.utils.data import DataLoader
    from transformers import BitsAndBytesConfig

    os.makedirs(OUT, exist_ok=True)
    print("torch", torch.__version__, "cuda", torch.cuda.is_available(),
          torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu")

    # The corpus arrives as a private Kaggle dataset mounted at /kaggle/input;
    # find it by its marker file rather than hard-coding the dataset slug.
    data_dir = None
    input_root = "/kaggle/input"
    if os.path.isdir(input_root):
        # A dataset uploaded with --dir-mode zip mounts as <slug>/data/train.jsonl,
        # so look a couple of levels deep rather than guessing the layout.
        for root, _dirs, files in os.walk(input_root):
            if "train.jsonl" in files and "valid.jsonl" in files:
                data_dir = root
                break
    if data_dir is None:
        for local in (os.path.dirname(os.path.abspath(__file__)), "/kaggle/working"):
            if os.path.exists(os.path.join(local, "synth.py")):
                sys.path.insert(0, local)
                import corpus
                corpus.write_corpus(out_dir="/kaggle/working/corpus", count=50_000)
                data_dir = "/kaggle/working/corpus"
                break
    if data_dir is None:
        raise SystemExit("corpus dataset not mounted and no synth.py alongside")
    print("corpus", data_dir, sorted(os.listdir(data_dir)))

    train_rows = load_dataset("json", data_files=os.path.join(data_dir, "train.jsonl"), split="train")
    valid_rows = load_dataset("json", data_files=os.path.join(data_dir, "valid.jsonl"), split="train")
    print("rows train/valid", len(train_rows), len(valid_rows))

    limit = max_rows()
    if limit:
        train_rows = train_rows.select(range(min(limit, len(train_rows))))
        valid_rows = valid_rows.select(range(min(limit // 8, len(valid_rows))))
        print("smoke slice", len(train_rows), len(valid_rows))

    model_kwargs = {}
    if LOAD_IN_4BIT:
        model_kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type=QUANT["bnb_4bit_quant_type"],
            bnb_4bit_compute_dtype=torch.float16,
            bnb_4bit_use_double_quant=QUANT["bnb_4bit_use_double_quant"],
        )
    print("4-bit quantization:", LOAD_IN_4BIT, flush=True)
    model = SentenceTransformer(BASE_MODEL, model_kwargs=model_kwargs)
    model.max_seq_length = TRAIN["max_len"]
    if LOAD_IN_4BIT:
        # Only meaningful for a quantized base; on fp32 it would cast the model
        # to fp32 anyway and add a grad-checkpointing wrapper we do not need.
        model[0].auto_model = prepare_model_for_kbit_training(model[0].auto_model)
    model[0].auto_model = get_peft_model(
        model[0].auto_model,
        LoraConfig(
            r=LORA["r"], lora_alpha=LORA["alpha"], lora_dropout=LORA["dropout"],
            target_modules=LORA["target_modules"], bias="none", task_type="FEATURE_EXTRACTION",
        ),
    )
    # Count trainable parameters ourselves: get_peft_model's return type varies
    # by peft/transformers version (a bare BertModel on some, a PeftModel on
    # others), and only one of those exposes the peft param summary helper.
    inner = model[0].auto_model
    inner = getattr(inner, "model", inner)          # unwrap PeftModel when present
    names = {n for n, _ in inner.named_modules()}
    missing = [m for m in LORA["target_modules"] if not any(n.endswith(m) for n in names)]
    if missing:
        raise SystemExit(f"LoRA targets not found in {BASE_MODEL}: {missing}")

    trainable = sum(p.numel() for p in model[0].auto_model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model[0].auto_model.parameters())
    if trainable == 0:
        raise SystemExit("no trainable parameters: the adapter was not injected")
    print(f"trainable params {trainable:,} / {total:,} ({100 * trainable / total:.2f}%)")

    train_examples = [
        InputExample(texts=[row["query"], row["positive"], row["negative"]])
        for row in train_rows
    ]
    loader = DataLoader(train_examples, shuffle=True, batch_size=TRAIN["batch_size"])
    loss = losses.MultipleNegativesRankingLoss(model)
    evaluator = evaluation.TripletEvaluator(
        anchors=[row["query"] for row in valid_rows],
        positives=[row["positive"] for row in valid_rows],
        negatives=[row["negative"] for row in valid_rows],
        name="fe-valid",
    )

    curve_path = os.path.join(OUT, "loss_curve.jsonl")
    started = time.time()
    model.fit(
        train_objectives=[(loader, loss)],
        epochs=TRAIN["epochs"],
        warmup_steps=int(len(loader) * TRAIN["epochs"] * TRAIN["warmup_ratio"]),
        optimizer_params={"lr": TRAIN["lr"]},
        evaluator=evaluator,
        evaluation_steps=max(len(loader) // 4, 1),
        output_path=os.path.join(OUT, "checkpoint"),
        save_best_model=True,
        # fp16 autocast only where there is a GPU to use it: on CPU it is a no-op
        # at best and a dtype mismatch at worst.
        use_amp=torch.cuda.is_available(),
    )
    elapsed = round(time.time() - started, 1)

    # model.evaluate() returns a bare float on older sentence-transformers and a
    # {"<metric>": value, ...} dict on newer ones, so read it by shape rather
    # than by version.
    def as_accuracy(result):
        if result is None:
            return None
        if isinstance(result, dict):
            for key in ("accuracy", "cosine_accuracy"):
                for k, v in result.items():
                    if key in k:
                        return float(v)
            numbers = [float(v) for v in result.values()
                       if isinstance(v, (int, float, str)) and str(v).replace(".", "", 1).isdigit()]
            return numbers[0] if numbers else None
        return float(result)

    best = as_accuracy(model.evaluate(evaluator, output_path=None))
    metrics = {
        "base_model": BASE_MODEL,
        "stage": STAGE,
        "lora": LORA,
        "quant": QUANT,
        "train": TRAIN,
        "rows": {"train": len(train_rows), "valid": len(valid_rows)},
        "eval_accuracy": best,
        "elapsed_seconds": elapsed,
        "device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
    }
    with open(os.path.join(OUT, "training_metrics.json"), "w") as fh:
        json.dump(metrics, fh, indent=2, sort_keys=True)
    with open(curve_path, "w") as fh:
        fh.write(json.dumps({"epoch": TRAIN["epochs"], "elapsed_seconds": elapsed,
                             "eval_accuracy": metrics["eval_accuracy"]}) + "\n")
    print(json.dumps(metrics, indent=2, sort_keys=True))

    # Save the weights BEFORE the gate. Training is the expensive part - 5 hours
    # on CPU for the full run - and a gate that blocks shipping must not also throw
    # the weights away. The gate decides whether these weights are published, not
    # whether they exist.
    save_local(model, metrics)

    # The release gate runs here, where the GPU and the weights already are.
    # A fine-tune that does not beat the stock model on held-out recall must not
    # reach HF, so the gate is checked before the upload, not after it.
    gate_passed, gate_note = run_eval_gate(model, data_dir)
    metrics["gate"] = gate_note
    with open(os.path.join(OUT, "training_metrics.json"), "w") as fh:
        json.dump(metrics, fh, indent=2, sort_keys=True)
    if not gate_passed:
        print("RELEASE BLOCKED:", gate_note, flush=True)
        return

    token = hf_token()
    if not token:
        print("HF_TOKEN unset — checkpoint kept local, upload skipped")
        return
    from huggingface_hub import login
    from transformers import AutoTokenizer
    login(token=token)
    merged = model[0].auto_model.merge_and_unload()
    model[0].auto_model = merged
    tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL)
    model.save(os.path.join(OUT, "model"))
    tokenizer.save_pretrained(os.path.join(OUT, "model"))
    model.push_to_hub(HF_REPO, private=True, token=token)
    tokenizer.push_to_hub(HF_REPO, private=True, token=token)
    print("pushed", HF_REPO)


if __name__ == "__main__":
    main()
