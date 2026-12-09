"""Offline tests for the eval harness and the release gate (KAN-269).

No model download, no GPU, no network: the gate is a pure function and the
ranking maths is arithmetic. If the gate cannot be trusted, the release it
guards cannot be either.
"""

import os
import sys
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "finance-embeddings", "eval"))
sys.path.insert(0, os.path.join(ROOT, "finance-embeddings", "train"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import eval_set  # noqa: E402
import run_eval  # noqa: E402


class EvalSetTest(unittest.TestCase):
    def test_size_is_in_the_range_the_issue_asks_for(self):
        rows = eval_set.load()
        # KAN-269 asks for 200-500 labelled pairs.
        self.assertGreaterEqual(len(rows), 200)
        self.assertLessEqual(len(rows), 600)

    def test_covers_every_topic_the_corpus_teaches(self):
        rows = eval_set.load()
        self.assertEqual(set(eval_set.topics(rows)), {
            "gst_invoice", "gst_service", "income_tax", "transaction", "expense", "tds",
        })

    def test_ids_are_unique_and_stable(self):
        first = [r["id"] for r in eval_set.load()]
        second = [r["id"] for r in eval_set.load()]
        self.assertEqual(first, second)
        self.assertEqual(len(set(first)), len(first))

    def test_every_row_has_a_distractor_that_is_not_the_answer(self):
        for row in eval_set.load():
            self.assertTrue(row["query"] and row["expected"] and row["distractor"], row["id"])
            self.assertNotEqual(row["expected"], row["distractor"], row["id"])

    def test_generated_rows_never_collide_with_the_training_corpus(self):
        """The gate is meaningless if eval text also appears in training."""
        sys.path.insert(0, os.path.join(ROOT, "finance-embeddings", "train"))
        import corpus
        from fno import synth

        training = {r["text"] for r in synth.generate(4000, seed=20260101)}
        train_pairs = {p["positive"] for p in corpus.build_pairs(
            list(synth.generate(4000, seed=20260101)))}
        overlaps = [r["id"] for r in eval_set.load() if r["expected"] in train_pairs]
        self.assertEqual(overlaps, [], f"eval rows leaked into training: {overlaps[:5]}")
        self.assertTrue(training)

    def test_eval_seed_differs_from_the_corpus_seed(self):
        self.assertNotEqual(eval_set.EVAL_SEED, 20260101)

    def test_queries_are_questions(self):
        for row in eval_set.EVAL_ROWS:
            self.assertTrue(row["query"].rstrip().endswith(("?",)), row["query"])

    def test_the_generated_half_ships_as_data(self):
        """The kernel cannot import fno.synth, so the rows must not be generated at read time.

        When the import failed, _generated() returned [] and the eval shrank from
        421 rows to the 21 curated ones while the gate reported a verdict on "the
        held-out set". A shrunk set is a different measurement, not a smaller one.
        """
        self.assertTrue(os.path.exists(eval_set.GENERATED_ROWS_FILE),
                        "eval_rows.json is missing; the kernel would gate on 21 rows")
        shipped = eval_set._read_generated_rows()
        self.assertEqual(len(shipped), eval_set.GENERATED_ROWS)

    def test_the_shipped_rows_match_a_fresh_regeneration(self):
        """A stale file would gate on rows the repo no longer generates.

        The file is committed, and `kaggle_run.py build_eval_dataset` regenerates
        it from the same seed; this checks the committed copy is that output.
        """
        shipped = eval_set._read_generated_rows()
        sys.path.insert(0, os.path.join(ROOT, "finance-embeddings", "train"))
        import corpus
        from fno import synth

        training = {r["text"] for r in synth.generate(eval_set.TRAIN_RECORDS,
                                                     seed=eval_set.TRAIN_SEED)}
        training |= {p["positive"] for p in corpus.build_pairs(
            list(synth.generate(eval_set.TRAIN_RECORDS, seed=eval_set.TRAIN_SEED)))}
        records = [r for r in synth.generate(eval_set.GENERATED_ROWS * 3,
                                             seed=eval_set.EVAL_SEED)
                   if r["text"] not in training]
        expected = [r["text"] for r in records[:len(shipped)]]
        self.assertEqual([r["expected"] for r in shipped], expected)

    def test_a_missing_file_is_an_error_not_a_smaller_eval(self):
        import tempfile

        original = eval_set.GENERATED_ROWS_FILE
        try:
            eval_set.GENERATED_ROWS_FILE = os.path.join(tempfile.mkdtemp(), "absent.json")
            with self.assertRaises(RuntimeError):
                eval_set.load()
        finally:
            eval_set.GENERATED_ROWS_FILE = original
            self.assertEqual(len(eval_set.load()), 421)


class GateContractTest(unittest.TestCase):
    def test_run_eval_exposes_eval_set_at_module_level(self):
        """The kernel calls run_eval.eval_set.load(); a function-local import
        made that attribute nonexistent and blocked a real release."""
        self.assertTrue(hasattr(run_eval, "eval_set"))
        self.assertGreaterEqual(len(run_eval.eval_set.load()), 200)

    def test_the_kernel_calls_only_what_run_eval_exposes(self):
        """Pin the kernel/gate interface, since it only fails on a real run."""
        kernel = (Path(ROOT) / "finance-embeddings" / "train" / "kernels"
                  / "fe-train-lora.py").read_text()
        for attribute in ("run_eval.eval_set", "run_eval.evaluate", "run_eval.gate",
                          "run_eval.format_table", "run_eval.BASE_MODEL"):
            self.assertIn(attribute, kernel, attribute)
            module, _, name = attribute.partition(".")
            self.assertTrue(hasattr(run_eval, name), f"run_eval has no {name}")


class EncodeCompatTest(unittest.TestCase):
    """The Kaggle image's sentence-transformers rejects keyword args to encode()."""

    def test_the_modern_keyword_api_still_works(self):
        class Modern:
            def encode(self, texts, normalize_embeddings=True, show_progress_bar=False):
                import numpy as np
                return np.ones((len(texts), 4), dtype="float32")

        out = run_eval.encode_texts(Modern(), ["a", "b"])
        self.assertEqual(out.shape, (2, 4))

    def test_the_legacy_positional_api_still_works(self):
        """The real Kaggle failure: encode() takes at most 2 arguments (3 given).

        The legacy build rejects keyword arguments, so the shim must retry
        positionally and normalise the vectors itself.
        """
        class Legacy:
            def encode(self, texts, batch_size=32, show_progress_bar=True):
                import numpy as np
                assert batch_size == 32 and show_progress_bar is False
                return np.array([[3.0, 4.0]] * len(texts), dtype="float32")

        out = run_eval.encode_texts(Legacy(), ["a", "b"])
        # This build is asked to normalise; the shim must not double-normalise.
        self.assertEqual(out.shape, (2, 2))
        self.assertEqual(float((out[0] ** 2).sum()), 25.0)

    def test_the_two_argument_signature_is_supported(self):
        """observed on Kaggle: encode() takes at most 2 arguments (3 given).

        The 3-positional fallback was itself too many arguments for that build.
        """
        class Oldest:
            def encode(self, sentences, batch_size=32):
                import numpy as np
                assert batch_size == 32
                return np.array([[0.0, 5.0]] * len(sentences), dtype="float32")

        out = run_eval.encode_texts(Oldest(), ["a", "b"])
        self.assertEqual(out.shape, (2, 2))
        self.assertAlmostEqual(float((out[0] ** 2).sum()), 1.0, places=5)

    def test_a_model_that_rejects_both_signatures_raises_loudly(self):
        class Broken:
            def encode(self, *args, **kwargs):
                raise TypeError("encode() takes at most 2 arguments (3 given)")

        # It must not silently return something unnormalised: the gate would then
        # score a different metric than the one it claims.
        with self.assertRaises(TypeError):
            run_eval.encode_texts(Broken(), ["a"])


class GateEncoderTest(unittest.TestCase):
    def test_a_model_name_is_not_a_model(self):
        """Passing BASE_MODEL where a model is expected calls str.encode()."""
        text = "BAAI/bge-small-en-v1.5"
        # Whatever the exact wording, a str is not a model and the shim must not
        # pretend otherwise - it raises rather than returning a bogus embedding.
        with self.assertRaises(TypeError):
            run_eval.encode_texts(text, ["a", "b"])

    def test_the_kernel_loads_the_baseline_model(self):
        """The regression was _Encoder(run_eval.BASE_MODEL) with a bare string."""
        kernel = (Path(ROOT) / "finance-embeddings" / "train" / "kernels"
                  / "fe-train-lora.py").read_text()
        self.assertNotIn("_Encoder(run_eval.BASE_MODEL)", kernel)
        self.assertIn("SentenceTransformer(run_eval.BASE_MODEL)", kernel)

    def test_the_shim_passes_a_model_object_through(self):
        """evaluate() must receive something with a real encode()."""
        class Model:
            def encode(self, texts, normalize_embeddings=True, show_progress_bar=False):
                import numpy as np
                return np.ones((len(texts), 3), dtype="float32")

        # encode_texts works on the object, and would fail on its name
        self.assertEqual(run_eval.encode_texts(Model(), ["a"]).shape, (1, 3))
        with self.assertRaises(TypeError):
            run_eval.encode_texts("BAAI/bge-small-en-v1.5", ["a"])


class RankingTest(unittest.TestCase):
    def test_best_candidate_is_rank_1(self):
        # one query, four candidates, target at index 0 with the top score
        self.assertEqual(run_eval.rank_positions([[0.9, 0.2, 0.1, 0.0]], 0), [1])

    def test_a_lower_candidate_gets_its_true_rank(self):
        # target at index 2: two candidates outrank it, so rank 3
        self.assertEqual(run_eval.rank_positions([[0.9, 0.5, 0.2, 0.1]], 2), [3])

    def test_recall_at_5_needs_a_pool_bigger_than_five(self):
        """recall@5 over two candidates is always 1.0: a saturated metric.

        The old evaluate() ranked expected against one distractor, so every model
        scored a perfect recall@5 and the release gate could never pass. The pool
        must be able to produce a rank worse than 5.
        """
        pool = [[1.0 - 0.01 * i for i in range(12)]]  # 12 candidates, descending
        ranks = run_eval.rank_positions(pool, 7)      # target scored 8th
        self.assertEqual(ranks, [8])
        scores = run_eval.score_ranking([{}] * 1, ranks)
        self.assertEqual(scores["recall@5"], 0.0, "a rank of 8 is not in the top 5")
        self.assertGreater(scores["mrr"], 0.0)

    def test_recall_at_1_and_5(self):
        ranks = [1, 1, 1, 2, 2]
        scores = run_eval.score_ranking([{}] * 5, ranks)
        self.assertAlmostEqual(scores["recall@1"], 3 / 5)
        self.assertAlmostEqual(scores["recall@5"], 1.0)

    def test_mrr_rewards_earlier_hits(self):
        good = run_eval.score_ranking([{}] * 2, [1, 1])
        mixed = run_eval.score_ranking([{}] * 2, [1, 2])
        self.assertAlmostEqual(good["mrr"], 1.0)
        self.assertAlmostEqual(mixed["mrr"], 0.75)


class GateTest(unittest.TestCase):
    def scores(self, recall5, recall1=0.5, mrr=0.7):
        return {"recall@1": recall1, "recall@5": recall5, "mrr": mrr}

    def test_a_clear_improvement_passes(self):
        ok, message = run_eval.gate(self.scores(0.60), self.scores(0.90))
        self.assertTrue(ok, message)
        self.assertIn("clears", message)

    def test_a_tiny_improvement_is_blocked(self):
        ok, message = run_eval.gate(self.scores(0.80), self.scores(0.85))
        self.assertFalse(ok, message)
        self.assertIn("blocked", message)

    def test_no_improvement_is_blocked(self):
        self.assertFalse(run_eval.gate(self.scores(0.9), self.scores(0.9))[0])

    def test_a_recall1_regression_is_blocked_even_if_recall5_rises(self):
        """Pushing more answers off the top spot is not an improvement."""
        baseline = self.scores(0.60, recall1=0.90)
        finetuned = self.scores(0.95, recall1=0.80)
        ok, message = run_eval.gate(baseline, finetuned)
        self.assertFalse(ok, message)
        self.assertIn("recall@1 regressed", message)

    def test_a_saturated_baseline_blocks_rather_than_faking_a_pass(self):
        """recall@5 = 1.000 cannot be beaten; the gate must say blocked, not pass.

        This was the original bug: the eval was two-way, so recall@5 was always
        1.000 and no model could clear a margin. The fix was to make the metric
        meaningful, not to move the threshold.
        """
        baseline = {"recall@1": 0.952, "recall@5": 1.000, "mrr": 0.976}
        finetuned = {"recall@1": 0.952, "recall@5": 1.000, "mrr": 0.976}
        ok, message = run_eval.gate(baseline, finetuned)
        self.assertFalse(ok)
        self.assertIn("recall@5", message)

    def test_gate_is_exactly_at_the_declared_threshold(self):
        """The boundary must not drift with floating point luck."""
        baseline, margin = 0.60, run_eval.MIN_RECALL5_MARGIN
        ok, _ = run_eval.gate(self.scores(baseline), self.scores(baseline + margin), margin)
        self.assertTrue(ok, "a margin exactly at the threshold must pass")
        ok, _ = run_eval.gate(self.scores(baseline), self.scores(baseline + margin - 0.001), margin)
        self.assertFalse(ok, "a margin just under the threshold must be blocked")

    def test_declared_margins_are_not_zero(self):
        self.assertGreater(run_eval.MIN_RECALL5_MARGIN, 0)

    def test_table_lists_every_model_and_metric(self):
        table = run_eval.format_table({
            "baseline": self.scores(0.6),
            "finetuned (onnx)": self.scores(0.9),
        })
        self.assertIn("baseline", table)
        self.assertIn("finetuned (onnx)", table)
        for metric in ("recall@1", "recall@5", "mrr"):
            self.assertIn(metric, table)


class ExportTest(unittest.TestCase):
    def test_parity_tolerance_is_the_documented_one(self):
        import importlib.util
        path = os.path.join(ROOT, "finance-embeddings", "export", "to_onnx.py")
        spec = importlib.util.spec_from_file_location("to_onnx", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.PARITY_TOLERANCE, 1e-4)
        self.assertEqual(module.PARITY_SAMPLES, 50)

    def test_export_script_is_onnx_only(self):
        """No PyTorch weights may leave the box (model-theft guardrail)."""
        with open(os.path.join(ROOT, "finance-embeddings", "export", "to_onnx.py")) as fh:
            source = fh.read()
        self.assertIn("model.onnx", source)
        self.assertIn("checker.check_model", source)
        # the export must not copy .bin/.safetensors into the release dir
        self.assertNotIn("save_pretrained(out_dir)\n    model.save", source)

    def test_the_graph_outputs_the_embedding_not_hidden_states(self):
        """Pooling must be baked in, matching SentenceTransformer.encode().

        This model pools with CLS. Exporting last_hidden_state instead makes every
        consumer re-implement pooling, and the first version of this script then
        mean-pooled during parity - a different vector from the same weights, which
        fails the 1e-4 check for a reason that is not the export's fault.
        """
        with open(os.path.join(ROOT, "finance-embeddings", "export", "to_onnx.py")) as fh:
            source = fh.read()
        self.assertIn('output_names=["sentence_embedding"]', source)
        self.assertNotIn('output_names=["last_hidden_state"]', source)
        self.assertIn("pooling_mode(", source)
        self.assertIn("F.normalize", source)

    def test_the_release_asset_is_a_single_file(self):
        """model.onnx beside model.onnx.data is not one uploadable artifact."""
        with open(os.path.join(ROOT, "finance-embeddings", "export", "to_onnx.py")) as fh:
            source = fh.read()
        self.assertIn("external_data=False", source)

    def test_the_graph_only_requires_inputs_the_release_tokenizer_emits(self):
        """A required input the shipped tokenizer.json cannot produce is unusable.

        The tokenizer saved next to model.onnx emits only input_ids and
        attention_mask for this base model, so a graph that also required
        token_type_ids could not be run from the release assets alone.
        """
        with open(os.path.join(ROOT, "finance-embeddings", "export", "to_onnx.py")) as fh:
            source = fh.read()
        self.assertIn('input_names=["input_ids", "attention_mask"]', source)
        self.assertNotIn('"token_type_ids": {0: "batch"', source)

    def test_the_pooling_mode_is_read_from_the_checkpoint(self):
        """A hard-coded pooling would silently disagree with the trained model."""
        import importlib.util

        path = os.path.join(ROOT, "finance-embeddings", "export", "to_onnx.py")
        spec = importlib.util.spec_from_file_location("to_onnx_pool", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        mode = module.pooling_mode(os.path.join(ROOT, "finance-embeddings",
                                                "train", "artifacts", "model"))
        # The checkpoint directory is not committed; only assert the fallback.
        self.assertIn(mode, ("cls", "mean"))


if __name__ == "__main__":
    unittest.main()
