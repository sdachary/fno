# fno finance embeddings v1

A `bge-small-en-v1.5` sentence-embedding model fine-tuned for Indian small-business
finance text: GST invoicing, income tax, TDS, ledger classification and expense
rules. It is the retrieval model behind the finance search in the KAN product
(KAN-264 / KAN-268 / KAN-269).

## What ships

| file | what it is |
|---|---|
| `model.onnx` | the exported encoder, one self-contained file (~129 MB) |
| `tokenizer.json` | the tokenizer, so a consumer needs nothing from PyTorch |
| `MODEL_CARD.md` | this file |

The ONNX graph takes `input_ids` and `attention_mask` (int64, shape
`[batch, sequence]`) and returns `sentence_embedding`, shape `[batch, 384]`,
already L2-normalised. Pooling is baked into the graph - it is **CLS**, which is
what this checkpoint was trained with - so a consumer must not pool the output
again. Compare vectors with a plain dot product.

Those are the only two inputs the shipped `tokenizer.json` produces, so the
graph runs from the release assets alone:

```python
import onnxruntime as ort
from transformers import AutoTokenizer

tok = AutoTokenizer.from_pretrained(".")          # next to model.onnx
session = ort.InferenceSession("model.onnx", providers=["CPUExecutionProvider"])
batch = tok(["Is input tax credit available on cloud hosting?"],
            padding=True, truncation=True, return_tensors="np")
vectors = session.run(None, batch)[0]             # [1, 384], unit norm
```

No PyTorch weights are published. That is a deliberate guardrail, not an
oversight: the model is the product.

## Model

* Base: [`BAAI/bge-small-en-v1.5`](https://huggingface.co/BAAI/bge-small-en-v1.5), 33M params, 384 dimensions.
* Fine-tune: LoRA, rank 16, alpha 32, dropout 0.05, on the `query` and `value`
  projections of all 12 encoder layers. 294,912 of 33,654,912 parameters were
  trainable (0.88%). The adapter is merged into the base weights, so the release
  is a plain encoder.
* Training: 1 epoch, batch 32, lr 2e-4, max sequence length 256, seed 42, CPU.

## Training data

**Synthetic only.** Every training and evaluation sentence comes from
`src/fno/synth.py` in the [fno](https://github.com/sdachary/fno) repository: fixed
vocabularies, a seeded PRNG, fictional vendors, and no GSTIN, PAN, account number,
phone number or any other real identifier. No real user data, no scraped text, no
customer records. The corpus is reproducible from the committed seed
(`20260101`), so the numbers below can be re-derived from the repository alone.

The held-out evaluation set uses a different seed (`991337`) and is filtered
against the training text, so no evaluation sentence appears in training. It
ships as data in `finance-embeddings/eval/eval_rows.json`.

## Released v1

* `KAN-268` - LoRA fine-tune on the synthetic corpus (45,000 train / 5,000 valid rows).
* `KAN-269` - evaluation harness, release gate, and this ONNX artifact.

## Licence

The base model is MIT-licensed; these weights inherit that permissive base and are
released for use within the KAN product. The training data is synthetic and
generated in-house, so no third-party corpus licence applies.
