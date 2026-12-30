"""Check that the speed comparison rejects changed prompts and speech."""
import unittest
from pathlib import Path

from compare_tiles import compare, load


class TileTests(unittest.TestCase):
    def setUp(self):
        folder = Path(__file__).parent / "results/realtime"
        self.control = load(folder / "tile4-0.jsonl")
        self.trial = load(folder / "tile4-16.jsonl")

    def test_matched_runs(self):
        row = compare(self.control, self.trial)
        self.assertAlmostEqual(row["prefill_gain_pct"], 38.70, delta=.02)
        self.assertEqual(row["end_lag_ms"], self.trial["last_lag_ms"])

    def test_changed_work_or_output(self):
        for key in ("model", "input_sha256", "session_update_sha256", "prefill_tokens",
                    "samples", "text", "output_sha256", "context", "decode_tokens"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                compare(self.control, {**self.trial, key: None})
