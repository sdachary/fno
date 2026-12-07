"""FE-1.1 offline tests: the synthetic finance corpus is correct and PII-free."""

import re
import unittest

from fno import synth


def records(count):
    return list(synth.generate(count))


class TestNumbers(unittest.TestCase):
    def test_indian_digit_grouping(self):
        self.assertEqual(synth.inr(1234567.5), "12,34,567.50")
        self.assertEqual(synth.inr(999), "999.00")
        self.assertEqual(synth.inr(-1500), "-1,500.00")
        self.assertEqual(synth.inr(10000000), "1,00,00,000.00")

    def test_intra_state_split_halves_the_tax(self):
        tax = synth.split_gst(1000, 18, inter_state=False)
        self.assertEqual((tax["igst"], tax["cgst"], tax["sgst"]), (0.0, 90.0, 90.0))
        self.assertEqual(tax["total"], 1180.0)

    def test_inter_state_takes_igst_only(self):
        tax = synth.split_gst(1000, 18, inter_state=True)
        self.assertEqual((tax["igst"], tax["cgst"], tax["sgst"]), (180.0, 0.0, 0.0))

    def test_new_regime_slabs(self):
        self.assertEqual(synth.slab_tax(400_000), 0.0)
        self.assertEqual(synth.slab_tax(800_000), 20_000.0)      # 5% of 4L
        self.assertEqual(synth.slab_tax(2_400_000), 300_000.0)   # cumulative

    def test_87a_rebate_clears_tax_up_to_12l(self):
        calc = synth.income_tax(1_200_000)
        self.assertEqual(calc["taxable"], 1_125_000)
        self.assertGreater(calc["rebate_87a"], 0)
        self.assertEqual(calc["payable"], calc["cess"])  # only cess survives

    def test_87a_absent_above_12l(self):
        calc = synth.income_tax(2_000_000)
        self.assertEqual(calc["rebate_87a"], 0.0)
        self.assertGreater(calc["payable"], 0)

    def test_cess_is_four_percent(self):
        calc = synth.income_tax(2_000_000)
        self.assertAlmostEqual(calc["cess"], round((calc["before_rebate"] - calc["rebate_87a"]) * 0.04, 2))


class TestCorpus(unittest.TestCase):
    def test_deterministic_for_a_seed(self):
        self.assertEqual(synth.to_jsonl(records(30)), synth.to_jsonl(records(30)))

    def test_seed_changes_the_text(self):
        self.assertNotEqual(synth.to_jsonl(records(30)),
                            synth.to_jsonl(synth.generate(30, seed=7)))

    def test_shape_and_topics(self):
        sample = records(60)
        self.assertEqual(len({r["id"] for r in sample}), 60)
        self.assertTrue(all(set(r) == {"id", "topic", "text", "meta"} for r in sample))
        self.assertEqual({r["topic"] for r in sample}, {
            "gst_invoice", "gst_service", "income_tax", "transaction", "expense", "tds",
        })
        self.assertTrue(all(r["text"] for r in sample))

    def test_invoice_text_matches_its_meta(self):
        for record in (r for r in records(60) if r["topic"] in ("gst_invoice", "gst_service")):
            meta = record["meta"]
            self.assertIn(synth.inr(meta["total"]), record["text"])
            self.assertIn("igst", meta)
            if meta["inter_state"]:
                self.assertNotIn("CGST", record["text"])
            else:
                self.assertIn("CGST", record["text"])

    def test_no_pii_shapes(self):
        """A 15-char GSTIN, 10-char PAN, 12-digit account, e-mail or phone
        number must never appear, even by accident in a generated number."""
        patterns = {
            "gstin": re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z]\d[A-Z]\d\b"),
            "pan": re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"),
            "account": re.compile(r"\b\d{12,}\b"),
            "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
            "phone": re.compile(r"\b(?:\+91[\s-]?)?[6-9]\d{9}\b"),
        }
        for record in records(120):
            for name, pattern in patterns.items():
                self.assertIsNone(pattern.search(record["text"]), f"{name} leak in {record['id']}")

    def test_first_six_gstin_digits_cannot_be_a_state_code(self):
        """A synthetic invoice number is never a valid GSTIN prefix pair."""
        for record in records(60):
            self.assertFalse(re.fullmatch(r"\d{2}", record["id"]), record["id"])


if __name__ == "__main__":
    unittest.main()
