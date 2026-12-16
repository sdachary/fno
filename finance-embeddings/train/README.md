# Finance embeddings — training (FE-1.2)

Trains a finance-domain sentence-embedding model on **synthetic-only** data
(KAN-267) with the free-Kaggle-GPU pattern already proven in `nisha`
(`kaggle_run.py`: push → poll → pull outputs → delete).

```
finance-embeddings/train/
  corpus.py              synth records -> (query, positive, hard negative) triples
  kaggle_run.py          push/poll/pull/delete, token substituted at push time
  kernels/fe-train-lora.py   the kernel that Kaggle runs
  PROVENANCE.md          synthetic-only provenance note (KAN-299)
  artifacts/             pulled outputs (gitignored)
```

## Corpus

`corpus.py` calls `fno.synth` and turns every record into a question a person
would type (`query`) plus the record text (`positive`). The `negative` is a
**different record of the same topic**, so in-batch topic keywords cannot solve
the task; the model has to read the rupees. 50k records → ~50k triples, split
90/10 train/valid, byte-identical for a given seed. `corpus.manifest.json`
records the seed, counts, per-topic distribution and SHA-256 of both splits;
`PROVENANCE.md` explains why no real user data enters the pipeline.

```bash
PYTHONPATH=src python3 finance-embeddings/train/corpus.py --out /tmp/fe-corpus
```

## Training config (exact)

| Item | Value |
|---|---|
| Base model | `BAAI/bge-small-en-v1.5` (384-dim, 33M params) |
| Method | LoRA on fp32 weights, fp16 autocast (see note) |
| `r` / `alpha` / `dropout` | **16 / 32 / 0.05** |
| Target modules | **`query`, `value`** (BERT naming — see note) |
| Loss | `MultipleNegativesRankingLoss` over (query, positive, negative) |
| Epochs / batch / lr | 1 / 32 / 2e-4, warmup 5%, max_len 256, seed 42 |
| Eval | `TripletEvaluator` on the 10% valid split |
| Output | merged safetensors + tokenizer → private HF repo `sdachary/finance-embeddings-v1` |

**On quantization.** KAN-268 asked for QLoRA (4-bit nf4). That exists to fit a
model too big for the card, and bge-small is 33M parameters — it occupies a T4
many times over in fp32. A real run proved the cost without the benefit: training
began, then bitsandbytes dequant died with `CUBLAS_STATUS_NOT_INITIALIZED`. The
default is now fp32 with fp16 autocast and the same adapter; `LOAD_IN_4BIT=1`
brings the quantized path back for a card that needs it. State the deviation in
the issue, not just here.

**On the target modules.** KAN-268 said `q`, `k`, `v`, `o`. That is the fused
projection naming of a Llama-style attention block; bge-small-en-v1.5 is
BERT-based and names its projections `query`, `key`, `value`, so the original
list matched nothing and a real run failed with `NoMatchingPeftModuleError`.
The adapter targets `query` and `value`: `query` is the projection that carries
the output side too, and `key` is skipped as in most BERT LoRA recipes because it
carries the least task signal. The kernel now raises if a target is missing, so
a base-model change cannot fail silently again.

## Which machine to run on

`--accelerator cpu|gpu|tpu` (default `cpu`). This is not a cosmetic choice:

| | behaviour for this model |
|---|---|
| `cpu` | queues almost at once; a smoke epoch took 5.5 min on a Kaggle CPU kernel |
| `gpu` | free T4; nine runs in one day were spent mostly queued with 29.86/30 GPU hours unused |
| `tpu` | v5e-8; queues quickly, 20h quota. Needs torch_xla and `xm.mark_step()` in the loop |

CPU is the default because bge-small is 33M parameters: the GPU buys minutes, not
capability, and the free-T4 queue costs hours. Use `gpu` for the full 50k run only
if a T4 is free; `tpu` is there when neither is.

## Run it

One command, from scratch:

```bash
python3 finance-embeddings/train/kaggle_run.py \
  --pull-to finance-embeddings/train/artifacts \
  --pattern 'training_metrics\.json|loss_curve\.jsonl'
```

Roughly 3-5 Kaggle hours on a T4/P100 for 50k triples at batch 32. `--keep`
leaves the kernel up for inspection; by default it is deleted once the metrics
are pulled, since the weights live on HF.

## Credentials

`HF_TOKEN` is read from `$HF_TOKEN` or from an env file at push time and
substituted into the kernel body (CLI-pushed kernels cannot read
`kaggle_secrets`). It is never committed and never printed. With no token the
kernel still trains and evaluates; it just skips the HF upload.

## Guardrails

* Synthetic text only — no real user data ever enters the corpus or training.
* `synth.py` emits no GSTIN, PAN, account number, e-mail or phone shape; the
  KAN-267 tests assert that over 120 records.
* No paid service: free Kaggle GPU, private HF repo on the free tier.
