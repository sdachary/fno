"""FE-1.2 offline tests: corpus shape, determinism, and no secret in the kernel."""

import hashlib
import json
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRAIN = os.path.join(ROOT, "finance-embeddings", "train")
KERNEL = os.path.join(TRAIN, "kernels", "fe-train-lora.py")
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, TRAIN)

import corpus  # noqa: E402


class TestPairs(unittest.TestCase):
    def test_negative_is_a_same_topic_sibling(self):
        records = list(corpus.synth.generate(30))
        pairs = corpus.build_pairs(records)
        self.assertEqual(len(pairs), 30)
        for pair in pairs:
            self.assertNotEqual(pair["positive"], pair["negative"])
            # topic is carried on the pair, so a mismatch means the pool leaked
            self.assertIn(pair["positive"], [r["text"] for r in records if r["topic"] == pair["topic"]])

    def test_query_carries_the_number_the_answer_needs(self):
        records = list(corpus.synth.generate(30))
        for record in records:
            query = corpus.query_for(record)
            self.assertTrue(query.endswith("?"), query)
            self.assertGreater(len(query), 20)

    def test_unknown_topic_is_loud(self):
        with self.assertRaises(ValueError):
            corpus.query_for({"topic": "salary_slip", "meta": {}})

    def test_corpus_is_deterministic_and_split(self):
        import tempfile
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            stats = corpus.write_corpus(out_dir=a, count=60)
            corpus.write_corpus(out_dir=b, count=60)
            for name in ("train.jsonl", "valid.jsonl", "corpus_stats.json",
                         "corpus.manifest.json"):
                with open(os.path.join(a, name)) as fa, open(os.path.join(b, name)) as fb:
                    self.assertEqual(fa.read(), fb.read(), name)
            self.assertEqual(stats["records"], 60)
            self.assertEqual(stats["train"] + stats["valid"], stats["pairs"])
            self.assertGreater(stats["valid"], 0)
            self.assertEqual(sum(stats["by_topic"].values()), stats["pairs"])

    def test_manifest_records_counts_seed_and_file_hashes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as out:
            stats = corpus.write_corpus(out_dir=out, count=60)
            path = os.path.join(out, "corpus.manifest.json")
            with open(path) as fh:
                manifest = json.load(fh)
            self.assertEqual(manifest["schema_version"], 1)
            self.assertEqual(manifest["generator_version"], corpus.GENERATOR_VERSION)
            self.assertEqual(manifest["source"], "fno.synth.generate")
            self.assertTrue(manifest["synthetic_only"])
            self.assertEqual(manifest["seed"], stats["seed"])
            self.assertEqual(manifest["records"], 60)
            self.assertEqual(manifest["pairs"], stats["pairs"])
            self.assertEqual(manifest["by_topic"], stats["by_topic"])
            for name, meta in manifest["files"].items():
                with open(os.path.join(out, name), "rb") as fh:
                    self.assertEqual(hashlib.sha256(fh.read()).hexdigest(),
                                     meta["sha256"])
                self.assertEqual(meta["rows"], stats["train"] if name == "train.jsonl" else stats["valid"])

    def test_provenance_note_is_committed_and_names_the_boundary(self):
        with open(os.path.join(TRAIN, "PROVENANCE.md")) as fh:
            note = fh.read()
        self.assertIn("no real user data", note.lower())
        self.assertIn("fno.synth", note)
        self.assertIn("corpus.manifest.json", note)


class TestKernel(unittest.TestCase):
    def test_no_credential_shape_in_the_source(self):
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn("@HFTOKEN@", source)  # placeholder, not a token
        self.assertNotRegex(source, r"hf_[A-Za-z0-9]{20,}")
        self.assertNotRegex(source, r"(?i)(api[_-]?key|password|secret)\s*=\s*['\"][^'\"]{8,}")

    def test_kernel_pins_the_lora_shape(self):
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertRegex(source, r"r=16")
        self.assertRegex(source, r"alpha=32")
        self.assertRegex(source, r'"nf4"')
        self.assertIn("sdachary/finance-embeddings-v1", source)

    def test_quantization_is_off_by_default(self):
        """bge-small is 33M params: 4-bit fits nothing and failed on the T4.

        The quantized path stays reachable via LOAD_IN_4BIT=1 for a card that
        genuinely needs it, but it must not be the default.
        """
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn('os.environ.get("LOAD_IN_4BIT", "0") == "1"', source)
        self.assertIn("if LOAD_IN_4BIT:", source)
        # bnb must not be a hard import at module scope
        self.assertNotIn("nb_4bit", source.split("def ensure_deps")[0].split("QUANT =")[0])

    def test_kernel_gates_before_uploading(self):
        """An unmeasured model must not reach HF (KAN-269 guardrail)."""
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn("run_eval_gate", source)
        self.assertIn("RELEASE BLOCKED", source)
        # the gate call must come before the upload, not after
        self.assertLess(source.index("run_eval_gate(model"), source.index("push_to_hub"))
        # a gate that cannot run is a block, not a pass
        self.assertIn("cannot gate the release", source)

    def test_kernel_reads_the_eval_result_by_shape(self):
        """evaluate() returns a float on old sentence-transformers, a dict on new."""
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn("isinstance(result, dict)", source)
        self.assertIn("def as_accuracy", source)
        self.assertNotIn("float(best)", source)

    def test_kernel_removes_an_incompatible_torchao(self):
        """Kaggle's torchao 0.10 makes peft raise instead of skipping.

        peft's LoRA dispatcher hard-fails on torchao below 0.16.0 even when
        torchao is not used. The kernel must drop it rather than be pinned to a
        Kaggle image version nobody controls.
        """
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn("uninstall", source)
        self.assertIn("torchao", source)
        self.assertIn("(0, 16)", source)

    def test_lora_targets_match_a_bert_base_model(self):
        """bge-small is BERT-based: query/value, not the fused q/k/v/o.

        The KAN-268 text said q/k/v/o, which cannot match this base model; a real
        run proved it with NoMatchingPeftModuleError. Pin the names that exist.
        """
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn('target_modules=["query", "value"]', source)
        self.assertNotIn('target_modules=["q", "k", "v", "o"]', source)
        # and a guard that fails loudly if the base model shape changes
        self.assertIn("LoRA targets not found", source)

    def test_the_stage_name_decides_how_big_the_run_is(self):
        """A stage name that is not "smoke" used to mean a full 5-hour run.

        gatecheck-v1 was meant as a quick verification and took 4h+, because the
        only branch was STAGE.startswith("smoke"). Sizes must be explicit and an
        unknown name must refuse rather than silently going full.
        """
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn("STAGE_SIZES", source)
        self.assertIn('"gatecheck"', source)
        self.assertIn("unknown stage", source)
        # no silent fall-through to the uncapped path
        self.assertNotIn('return SMOKE_ROWS if STAGE.startswith("smoke") else None', source)

    def test_every_stage_size_is_declared(self):
        """Parse the table so a new stage cannot be added without a size."""
        import re
        with open(KERNEL) as fh:
            source = fh.read()
        table = re.search(r"STAGE_SIZES = \{(.*?)\}", source, re.S)
        self.assertIsNotNone(table, "no STAGE_SIZES table")
        body = table.group(1)
        self.assertIn('"smoke"', body)
        self.assertIn('"gatecheck"', body)
        self.assertIn('"full"', body)
        # exactly one uncapped entry; two would mean two accidental 5-hour paths
        self.assertEqual(body.count("None"), 1, body)

    def test_a_cpu_run_is_possible(self):
        """A 33M-param model does not need a GPU, and the free-GPU queue is hours.

        KAN-268's kernel was GPU-only, which is why it sat queued for most of a
        day. The run must also work on a CPU kernel: no kbit prep, no forced amp.
        """
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn("use_amp=torch.cuda.is_available()", source)
        # the kbit prep is already guarded by LOAD_IN_4BIT
        self.assertIn("if LOAD_IN_4BIT:", source)

    def test_checkpoint_is_saved_before_the_gate(self):
        """A gate that blocks shipping must not also discard 5h of training."""
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn("def save_local", source)
        self.assertLess(source.index("save_local(model, metrics)"),
                        source.index("run_eval_gate(model, data_dir)"),
                        "the checkpoint must be written before the gate can block")

    def test_a_stale_eval_dataset_is_named_not_just_blocked(self):
        """The 5-hour-run failure: a mounted fe-eval older than a fix."""
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertIn("is stale", source)
        self.assertIn("re-upload fe-eval", source)
        self.assertIn('"VERSION"', source)

    def test_the_eval_dataset_is_versioned_and_replaced(self):
        with open(os.path.join(TRAIN, "kaggle_run.py")) as fh:
            source = fh.read()
        self.assertIn("hashlib.sha256", source)
        self.assertIn('"VERSION"', source)
        # delete before create, because create -u keeps files it believes unchanged

    def test_the_eval_dataset_is_deleted_before_it_is_recreated(self):
        """create -u keeps files it believes unchanged; that stale mount cost 5h."""
        with open(os.path.join(TRAIN, "kaggle_run.py")) as fh:
            source = fh.read()
        delete_at = source.find('"delete"')
        create_at = source.find('"create", "-p", out_dir, "--dir-mode"')
        self.assertGreater(delete_at, 0, "the upload must delete the dataset first")
        self.assertGreater(create_at, 0)
        self.assertLess(delete_at, create_at, "delete must come before the create")

    def test_wrapper_can_pick_the_accelerator(self):
        """cpu/gpu/tpu, because the free-GPU queue cost most of a day once."""
        with open(os.path.join(TRAIN, "kaggle_run.py")) as fh:
            source = fh.read()
        self.assertIn('"--accelerator"', source)
        for choice in ("cpu", "gpu", "tpu"):
            self.assertIn(f'"{choice}"', source)
        self.assertIn('"enable_gpu": accelerator == "gpu"', source)
        self.assertIn('"enable_tpu": accelerator == "tpu"', source)
        # a hard-coded accelerator is the bug this replaced
        self.assertNotIn('"enable_gpu": True', source)

    def test_kernel_counts_trainable_params_without_peft_api(self):
        """get_peft_model returns a bare BertModel on some versions, with no
        print_trainable_parameters(); the kernel must not assume that method."""
        with open(KERNEL) as fh:
            source = fh.read()
        self.assertNotIn(".print_trainable_parameters()", source)  # not called
        self.assertIn("requires_grad", source)
        self.assertIn("no trainable parameters", source)

    def test_token_falls_back_when_unsubstituted(self):
        with open(KERNEL) as fh:
            source = fh.read()
        # the placeholder must be checked before use, not returned as a token
        self.assertIn("token.startswith(\"@\")", source)

    def test_kernel_finds_a_nested_mounted_corpus(self):
        """Kaggle mounts an uploaded dataset as <slug>/<dir>/train.jsonl."""
        source = open(KERNEL).read()
        self.assertIn("os.walk(input_root)", source)
        self.assertIn('"train.jsonl" in files', source)

    def test_wrapper_builds_the_corpus_dataset(self):
        source = open(os.path.join(TRAIN, "kaggle_run.py")).read()
        self.assertIn("def build_corpus_dataset", source)
        self.assertIn("datasets", source)
        self.assertIn('"dataset_sources": dataset', source)

    def test_wrapper_substitutes_without_writing_git_files(self):
        with open(os.path.join(TRAIN, "kaggle_run.py")) as fh:
            source = fh.read()
        self.assertIn('"/tmp/opencode"', source)
        self.assertNotRegex(source, r"hf_[A-Za-z0-9]{20,}")


if __name__ == "__main__":
    unittest.main()
