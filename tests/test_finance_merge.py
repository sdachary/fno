"""Offline tests for the LoRA merge (KAN-269).

The arithmetic is the thing to get right: W_merged = W_base + (alpha/r) * B @ A.
A wrong scale silently produces a model that loads and encodes and scores worse
than the base - which is exactly the failure the release gate exists to catch,
so it should not be reachable through a merge bug.

No torch-heavy checkpoint is built here: the merge takes a state dict, so a tiny
synthetic one exercises the whole path without a 128 MB fixture.
"""

import importlib.util
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "finance-embeddings", "export", "merge_lora.py")

spec = importlib.util.spec_from_file_location("merge_lora", PATH)
merge_lora = importlib.util.module_from_spec(spec)
spec.loader.exec_module(merge_lora)

try:
    import torch  # noqa: F401
    import safetensors  # noqa: F401
    HAVE_TORCH = True
except ImportError:  # the release-box venv has torch; the dev box may not
    HAVE_TORCH = False


class ScaleTest(unittest.TestCase):
    def test_the_default_scale_is_alpha_over_r(self):
        """The kernel trains with alpha=32, r=16, so the folded scale is 2.0."""
        always = os.path.join(ROOT, "no-such-checkpoint")
        scale, source = merge_lora.adapter_scale(always)
        self.assertEqual(scale, 2.0)
        self.assertIn("default", source)

    def test_an_adapter_config_wins_over_the_defaults(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "adapter_config.json"), "w") as fh:
                json.dump({"lora_alpha": 64, "r": 16}, fh)
            scale, source = merge_lora.adapter_scale(tmp)
            self.assertEqual(scale, 4.0)
            self.assertTrue(source.endswith("adapter_config.json"))


@unittest.skipUnless(HAVE_TORCH, "needs torch + safetensors to build a checkpoint")
class MergeTest(unittest.TestCase):
    """Merge a synthetic checkpoint: 2x2 base weight plus a rank-1 adapter."""

    def build(self, tmp):
        import torch
        from safetensors.torch import save_file

        base = torch.tensor([[1.0, 2.0], [3.0, 4.0]])
        # rank-1 adapter: A is 1x2, B is 2x1 -> B @ A is 2x2
        a = torch.tensor([[1.0, 0.0]])
        b = torch.tensor([[0.0], [1.0]])
        save_file({
            "m.base_layer.weight": base,
            "m.lora_A.default.weight": a,
            "m.lora_B.default.weight": b,
            "unrelated": torch.zeros(1),
        }, os.path.join(tmp, "model.safetensors"),
           metadata={"format": "pt"})

    def test_the_adapter_is_folded_with_the_scale(self):
        import json
        import tempfile

        import torch
        from safetensors.torch import load_file

        with tempfile.TemporaryDirectory() as tmp:
            self.build(tmp)
            report = merge_lora.merge(tmp, os.path.join(tmp, "out"))
            merged = load_file(os.path.join(tmp, "out", "model.safetensors"))
            # B @ A = [[0, 0], [1, 0]]; times alpha/r = 2 -> [[0,0],[2,0]]
            expected = torch.tensor([[1.0, 2.0], [5.0, 4.0]])
            self.assertTrue(torch.equal(merged["m.weight"], expected))
            self.assertNotIn("m.base_layer.weight", merged)
            self.assertNotIn("m.lora_A.default.weight", merged)
            self.assertIn("unrelated", merged)
            self.assertEqual(report["modules_merged"], 1)
            self.assertEqual(report["tensors_out"], 2)
            json.dumps(report)  # it must be printable

    def test_a_merged_checkpoint_is_named_as_already_merged(self):
        import tempfile

        import torch
        from safetensors.torch import save_file

        with tempfile.TemporaryDirectory() as tmp:
            save_file({"m.weight": torch.zeros(2, 2)},
                      os.path.join(tmp, "model.safetensors"))
            with self.assertRaises(SystemExit) as ctx:
                merge_lora.merge(tmp, os.path.join(tmp, "out"))
            self.assertIn("already merged", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
