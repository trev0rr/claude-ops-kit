"""Tests for optional/sealed-lane/ledger.py: one total, a hard stop line, numbers only, fail closed."""
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parents[1] / "optional" / "sealed-lane"
sys.path.insert(0, str(MODULE_DIR))

import ledger  # noqa: E402


class LedgerCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "spend.jsonl"

    def test_record_then_totals(self) -> None:
        book = ledger.SpendLedger(self.path, stop_line_usd=9.0)
        self.assertEqual(book.totals(), {"total": 0.0, "calls": 0, "providers": {}})
        book.record("model_api", 0.25, {"input_tokens": 1200, "output_tokens": 300})
        self.assertAlmostEqual(book.record("lookup_api", 0.5), 0.75)
        totals = ledger.SpendLedger(self.path).totals()
        self.assertAlmostEqual(totals["total"], 0.75)
        self.assertEqual(totals["calls"], 2)
        self.assertEqual(set(totals["providers"]), {"model_api", "lookup_api"})

    def test_check_refuses_past_the_stop_line(self) -> None:
        book = ledger.SpendLedger(self.path, stop_line_usd=1.0)
        book.record("model_api", 0.75)
        self.assertAlmostEqual(book.check("model_api", 0.25), 0.0)
        with self.assertRaises(ledger.SpendCapReached):
            book.check("model_api", 0.26)
        with self.subTest("no stop line means no paid call"), self.assertRaises(ledger.SpendCapReached):
            ledger.SpendLedger(self.path).check("model_api", 0.01)

    def test_text_and_bad_amounts_are_refused(self) -> None:
        book = ledger.SpendLedger(self.path, stop_line_usd=9.0)
        bad_calls = (
            ("text in meta", lambda: book.record("model_api", 0.1, {"note": "a sentence from the store"})),
            ("a wordy meta key", lambda: book.record("model_api", 0.1, {"Some Words": 1})),
            ("a negative amount", lambda: book.record("model_api", -0.1)),
            ("an amount as text", lambda: book.record("model_api", "0.1")),
            ("a provider that is a sentence", lambda: book.record("Model API!", 0.1)),
        )
        for name, call in bad_calls:
            with self.subTest(name), self.assertRaises(ValueError):
                call()
        self.assertFalse(self.path.exists(), "a refused record writes nothing")

    def test_a_corrupt_line_fails_closed(self) -> None:
        book = ledger.SpendLedger(self.path, stop_line_usd=9.0)
        book.record("model_api", 0.1)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write("not json at all\n")
        for name, call in (("totals", book.totals), ("check", lambda: book.check("model_api", 0.01)),
                           ("record", lambda: book.record("model_api", 0.01))):
            with self.subTest(name), self.assertRaises(ledger.LedgerUnreadable):
                call()
        self.assertTrue(issubclass(ledger.LedgerUnreadable, ledger.SpendCapReached))


if __name__ == "__main__":
    unittest.main()
