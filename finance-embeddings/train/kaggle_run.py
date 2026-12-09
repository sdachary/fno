"""FE-1.2: push the training kernel to Kaggle, wait, pull the outputs, delete it.

The same lifecycle as ``nisha/kaggle_run.py`` (push -> poll -> pull -> delete),
because Kaggle is disposable compute in this project: weights go to HF, code
goes to git, so a finished kernel is garbage.

    PYTHONPATH=src python3 finance-embeddings/train/kaggle_run.py \
        --pull-to finance-embeddings/train/artifacts \
        --pattern 'training_metrics\\.json|loss_curve\\.jsonl'

Needs the Kaggle CLI logged in (``~/.kaggle/kaggle.json``). The HF token is
read from an environment file at push time and substituted into the kernel;
it is never written to git and never printed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KERNEL_SRC = os.path.join(HERE, "kernels", "fe-train-lora.py")
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_ENV = os.path.join(REPO_ROOT, "..", "nisha", "config.env")


def hf_token(env_file: str | None) -> str | None:
    """HF_TOKEN from the environment first, then from the given env file."""
    if os.environ.get("HF_TOKEN"):
        return os.environ["HF_TOKEN"]
    if env_file and os.path.exists(env_file):
        with open(env_file) as fh:
            for line in fh:
                if line.startswith("HF_TOKEN="):
                    return line.split("=", 1)[1].strip()
    return None


def sh(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if check and result.returncode:
        print(result.stdout[-800:], result.stderr[-1500:], file=sys.stderr)
        raise SystemExit(f"failed: {' '.join(cmd[:3])}")
    return result


def build_corpus_dataset(*, out_dir: str, user: str, count: int = 50_000) -> str:
    """Write the corpus and publish it as a private Kaggle dataset.

    A pushed kernel carries only its one code file, so corpus.py/synth.py cannot
    ride along; Kaggle mounts datasets at /kaggle/input instead. This is also
    the cheaper path: the 50k-triple corpus is built once and reused, instead of
    rebuilt inside every kernel run.
    """
    sys.path.insert(0, os.path.join(REPO_ROOT, "src"))
    sys.path.insert(0, HERE)
    import corpus  # noqa: PLC0415 - repo path set up just above

    data_dir = os.path.join(out_dir, "data")
    stats = corpus.write_corpus(out_dir=data_dir, count=count)
    slug = "fe-corpus"
    with open(os.path.join(out_dir, "dataset-metadata.json"), "w") as fh:
        json.dump({"title": slug, "id": f"{user}/{slug}", "licenses": [{"name": "CC0-1.0"}]}, fh, indent=1)
    print(f"corpus {stats['pairs']} pairs -> {data_dir}")
    # -u updates in place on a rerun, which is what a regenerated corpus wants.
    result = sh(["kaggle", "datasets", "create", "-p", out_dir, "-u", "--dir-mode", "zip"], check=False)
    if result.returncode:
        print(result.stderr[-800:], file=sys.stderr)
        raise SystemExit("dataset upload failed; the kernel needs it mounted")
    return f"{user}/{slug}"


def build_eval_dataset(*, out_dir: str, user: str) -> str:
    """Publish the eval harness + held-out set so the kernel can gate itself.

    The gate has to run where the weights are, and a pushed kernel carries only
    its one code file, so the harness travels as a dataset like the corpus does.
    """
    import shutil

    data_dir = os.path.join(out_dir, "eval")
    os.makedirs(data_dir, exist_ok=True)
    eval_root = os.path.join(REPO_ROOT, "finance-embeddings", "eval")
    digest = hashlib.sha256()
    for name in ("run_eval.py", "eval_set.py"):
        source = os.path.join(eval_root, name)
        shutil.copy(source, data_dir)
        with open(source, "rb") as fh:
            digest.update(fh.read())
    # The generated half of the held-out set, as data. The kernel cannot import
    # `fno.synth` or `corpus.py`, so without this file eval_set._generated()
    # degrades to [] and the gate scores 21 curated rows while reporting that it
    # scored the declared set. Regenerate it from the same seed as the repo:
    #
    #   PYTHONPATH=src:finance-embeddings/train:finance-embeddings/eval \
    #     python3 -c "import json, eval_set as e; json.dump(e._generated(e.GENERATED_ROWS), open(e.GENERATED_ROWS_FILE,'w'))"
    #
    # then this copies it. A dataset that shipped without it would gate on the
    # wrong corpus, so a missing file is a hard error here.
    rows_source = os.path.join(eval_root, "eval_rows.json")
    if not os.path.exists(rows_source):
        raise SystemExit(
            f"{rows_source} is missing; the kernel would gate on the 21 curated "
            "rows only. Generate it (see the comment above) before publishing.")
    shutil.copy(rows_source, data_dir)
    with open(rows_source, "rb") as fh:
        digest.update(fh.read())
    # A content hash, written into the dataset, is what makes a stale mount
    # visible. A 5-hour run once blocked because Kaggle served an older fe-eval
    # and the only symptom was a missing attribute.
    version = digest.hexdigest()[:12]
    with open(os.path.join(data_dir, "VERSION"), "w") as fh:
        fh.write(version + "\n")
    print(f"eval harness version {version}")
    with open(os.path.join(out_dir, "dataset-metadata.json"), "w") as fh:
        json.dump({"title": "fe-eval", "id": f"{user}/fe-eval",
                   "licenses": [{"name": "CC0-1.0"}]}, fh, indent=1)
    # Delete before create. `create -u` will not replace files it thinks are
    # unchanged, and a 5-hour run was lost to a mounted version that predated a
    # fix while the upload reported success.
    sh(["kaggle", "datasets", "delete", f"{user}/fe-eval", "--yes"], check=False)
    result = sh(["kaggle", "datasets", "create", "-p", out_dir, "--dir-mode", "zip"],
                check=False)
    if result.returncode:
        print(result.stderr[-800:], file=sys.stderr)
        raise SystemExit("eval dataset upload failed; the kernel needs it to gate")
    print(f"published eval dataset {user}/fe-eval version {version}")
    return f"{user}/fe-eval"


def push(*, kernel_id: str, user: str, source: str, token: str | None,
         stage: str, dataset: list[str], accelerator: str = "cpu") -> str:
    ref = f"{user}/{kernel_id}"
    stage_dir = os.path.join("/tmp/opencode", f"push-{kernel_id}")
    os.makedirs(stage_dir, exist_ok=True)
    name = os.path.basename(source)
    body = open(source).read().replace("@STAGE@", stage)
    if token:
        body = body.replace("@HFTOKEN@", token)
    with open(os.path.join(stage_dir, name), "w") as fh:
        fh.write(body)
    with open(os.path.join(stage_dir, "kernel-metadata.json"), "w") as fh:
        json.dump({"id": ref, "title": kernel_id, "code_file": name, "language": "python",
                   "kernel_type": "script", "is_private": True,
                   "enable_gpu": accelerator == "gpu",
                   "enable_tpu": accelerator == "tpu",
                   "enable_internet": True, "dataset_sources": dataset,
                   "kernel_sources": []}, fh, indent=1)
    print(sh(["kaggle", "kernels", "push", "-p", stage_dir]).stdout.strip().splitlines()[-1])
    return ref


def wait(ref: str, *, timeout: int) -> None:
    started = time.time()
    while True:
        out = sh(["kaggle", "kernels", "status", ref], check=False).stdout
        state = out.strip().split('"')[1] if '"' in out else out.strip()
        if "COMPLETE" in state:
            return
        if "ERROR" in state or "CANCEL" in state:
            raise SystemExit(f"{ref} {state} - see `kaggle kernels logs {ref}`")
        if time.time() - started > timeout:
            raise SystemExit(f"timed out after {timeout}s waiting on {ref}")
        print(f"  [{int(time.time() - started)}s] {state}", flush=True)
        time.sleep(30)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="run the FE-1.2 LoRA fine-tune on Kaggle")
    parser.add_argument("--id", default="fe-train-lora")
    parser.add_argument("--user", default="sdachary")
    parser.add_argument("--source", default=KERNEL_SRC)
    parser.add_argument("--pull-to", help="local output directory")
    parser.add_argument("--pattern", default=r"training_metrics\.json|loss_curve\.jsonl")
    parser.add_argument("--stage", default="all")
    parser.add_argument("--dataset", action="append", default=[],
                        help="prebuilt corpus dataset ref (default: build and upload fe-corpus)")
    parser.add_argument("--count", type=int, default=50_000, help="synthetic records in the corpus")
    parser.add_argument("--accelerator", default="cpu", choices=["cpu", "gpu", "tpu"],
                        help="cpu queues at once and is minutes for this model; gpu "
                             "(free T4) can sit in the queue for most of a day; tpu "
                             "(v5e-8) queues quickly and torch_xla handles fp32 fine")
    parser.add_argument("--env-file", default=DEFAULT_ENV, help="file holding HF_TOKEN")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--no-wait", action="store_true")
    parser.add_argument("--timeout", type=int, default=14400)
    args = parser.parse_args(argv)

    datasets = list(args.dataset)
    if not datasets:
        corpus_dir = os.path.join("/tmp/opencode", f"fe-corpus-{args.id}")
        os.makedirs(corpus_dir, exist_ok=True)
        datasets = [build_corpus_dataset(out_dir=corpus_dir, user=args.user,
                                         count=args.count)]
    eval_dir = os.path.join("/tmp/opencode", f"fe-eval-{args.id}")
    os.makedirs(eval_dir, exist_ok=True)
    datasets.append(build_eval_dataset(out_dir=eval_dir, user=args.user))

    ref = push(kernel_id=args.id, user=args.user, source=args.source,
               token=hf_token(args.env_file), stage=args.stage, dataset=datasets,
               accelerator=args.accelerator)
    if args.no_wait:
        return 0
    wait(ref, timeout=args.timeout)

    if args.pull_to:
        os.makedirs(args.pull_to, exist_ok=True)
        sh(["kaggle", "kernels", "output", ref, "-p", args.pull_to,
            "--file-pattern", args.pattern])
        pulled = sum(len(files) for _, _, files in os.walk(args.pull_to))
        print(f"pulled {pulled} file(s) -> {args.pull_to}")

    if args.keep:
        print(f"kept {ref}")
    else:
        sh(["kaggle", "kernels", "delete", ref, "--yes"], check=False)
        print(f"deleted {ref}")
    shutil.rmtree(os.path.join("/tmp/opencode", f"push-{args.id}"), ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
