"""Integrity checks for the published synthetic examples. No devices or network."""
from hashlib import sha256
import json
from pathlib import Path
import unittest
import wave

BASE = Path(__file__).parent
RESULTS = BASE / "results/realtime"


class Evidence(unittest.TestCase):
    def test_interruption_samples(self):
        for quant in (4, 8):
            row = json.loads((RESULTS / f"fullgate{quant}-gate.json").read_text())
            reference = json.loads((RESULTS / f"autocut{quant}-gate.json").read_text())
            path = BASE / f"samples/gate-q{quant}.wav"
            self.assertEqual(row["model"], reference["model"])
            self.assertEqual(row["input_sha256"], reference["input_sha256"])
            self.assertTrue(row["adaptive_buffer"])
            self.assertEqual(row["remaining_samples"], 0)
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), row["stereo_sha256"])
            with wave.open(str(path)) as clip:
                self.assertEqual(clip.getparams()[:3], (2, 2, 24000))
                # One microphone tick plus any queued tail, rounded to full frames.
                frames = row["processed"] * 50 + 1 + (row["drained_samples"] + 479) // 480
                self.assertEqual(clip.getnframes(), frames * 480)

    def test_paired_picture_runs(self):
        configs, moving, utterances, stills = set(), set(), set(), set()
        for quant in (4, 8):
            rows = [json.loads(line) for line in
                    (RESULTS / f"pairs{quant}.jsonl").read_text().splitlines()]
            self.assertEqual({row["slice_cap"] for row in rows}, {1, 2, 4, 5, 6})
            for row in rows:
                configs.add(row["session_update_sha256"])
                moving.add(row["input_sha256"])
                utterances.add(row["screen"]["input_sha256"])
                stills.add(row["screen"]["image_sha256"])
                self.assertTrue(row["fixture_verified"])
                self.assertEqual(row["slice_cap"], row["applied_slice_cap"])
                self.assertEqual(row["case"], "video-1080-1")
                self.assertEqual(row["image_count"], 16)
                self.assertFalse(row["screen"]["paced"])
                self.assertEqual(len(row["end_lag_series_ms"]), 16)
                self.assertEqual(row["late_units"], sum(v > 1000 for v in row["end_lag_series_ms"]))
        for hashes in configs, moving, utterances, stills:
            self.assertEqual(len(hashes), 1)
