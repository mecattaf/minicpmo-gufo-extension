"""Fixture answers and paced receipts. No devices, server or weights."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import wave

from report_walk import SHAPES, extract, review, rows
from timeline import Playback


EVIDENCE = Path(__file__).parent / "results/realtime"


class FixtureAnswers(unittest.TestCase):
    def test_recorded_shapes_and_order(self):
        for quant in (4, 8):
            captures = list(rows(EVIDENCE / f"live{quant}.jsonl"))
            shapes = {r["case"]: review(r) for r in captures if r["case"] in SHAPES}
            self.assertEqual(set(shapes), set(SHAPES))
            for result in shapes.values():
                self.assertIs(result["answers"][0]["correct"], True)
            repeated = review(next(r for r in captures if r["case"] == "repeat"))
            self.assertEqual([a["observed"] for a in repeated["answers"]], ["left", "right"]*2)
            self.assertTrue(all(a["correct"] for a in repeated["answers"]))

    def test_editor_controls_preserve_literal_misses(self):
        for quant, wrong in ((4, "3019"), (8, "30")):
            data = list(rows(EVIDENCE / f"e1q{quant}.jsonl"))
            full = review(next(r for r in data if r["case"] == "screen"))
            self.assertEqual(full["answers"][0]["observed"], wrong)
            self.assertIs(full["answers"][0]["correct"], False)
            crop = review(next(r for r in data if r["case"] == "crop"))
            self.assertIs(crop["answers"][0]["correct"], True)
            detail = {r["case"]: review(r) for r in rows(EVIDENCE / f"detailws{quant}.jsonl")}
            self.assertTrue(all(a["correct"] for a in detail["combined"]["answers"]))
            self.assertIs(detail["screen"]["answers"][0]["correct"], True)
            pair = detail["alternating"]["answers"]
            self.assertIs(pair[0]["correct"], True if quant == 4 else None)
            self.assertIs(pair[1]["correct"], True)

    def test_camera_and_motion_are_distinct(self):
        sample = next(r for r in rows(EVIDENCE / "e2trial4.jsonl") if r["case"] == "watch")
        self.assertIs(review(sample)["answers"][0]["correct"], True)
        for case, words, expected in (("camera", "The ball is on the right.", True),
                                      ("motion", "It moved from the left to the right.", True),
                                      ("motion", "From right to left.", False),
                                      ("camera", "It may be left or right.", None)):
            r = review(sample | dict(case=case, text=[[12, words]], images=sample["images"][:8]))
            self.assertIs(r["answers"][0]["correct"], expected)
            self.assertEqual(r["answers"][0]["literal"], words)
        disabled = review(sample | dict(images=[[i, "disabled"] for i, _ in sample["images"]]))
        self.assertTrue(disabled["fixture_problems"])
        self.assertIsNone(disabled["answers"][0]["correct"])
        cancelled = review(sample | dict(cancelled_units=[sample["text"][0][0]]))
        self.assertIsNone(cancelled["answers"][0]["correct"])

    def test_avoid_accidental_matches(self):
        for field, literal in (("color", "A blue cup and red ball."),
                               ("color", "The ball isn't red."),
                               ("color", "The wall is red."),
                               ("circle", "Perhaps right."),
                               ("circle", "Right now I see a circle."),
                               ("circle", "The square is on the right."),
                               ("motion", "Left to right to left."),
                               ("motion", "The ball is on the right."),
                               ("build_id", "7284 or 3281."),
                               ("build_id", "It has 7284 pixels."),
                               ("build_id", "There is one red ball."),
                               ("sum", "One, two, three, four, five."),
                               ("sum", "Four five six.")):
            self.assertIsNone(extract(field, literal), literal)
        self.assertEqual(extract("sum", "Eleven. Two plus two is four."), "4")
        self.assertEqual(extract("build_id", "5 9 3 2"), "5932")
        self.assertEqual(extract("build_id", "Three thousand two hundred forty-one."), "3241")

    def test_walk_with_context_decreases_and_no_timing_claim(self):
        short = next(rows(EVIDENCE / "shortroll.jsonl"))
        r = review(short)
        self.assertEqual(r["images"], {"accepted": 59, "missing": 1})
        self.assertEqual(r["context"]["decrease_units"], [281, 464, 645, 825])
        self.assertIsNone(r["timing"])
        self.assertNotIn("stale_ms", r["interruption"])
        self.assertIn("twenty", r["interruption"]["after_cue"])
        self.assertEqual([a["correct"] for a in r["answers"]], [True, True, True, None])
        self.assertTrue(review(short | dict(rejections={}))["fixture_problems"])
        ambiguous = review(short | dict(text=[[436, "One, two, three,"], [437, " four."]]))
        self.assertIsNone(ambiguous["answers"][-1]["correct"])
        self.assertIn("continuing", ambiguous["answers"][-1]["note"])

    def test_paced_walk_reuses_receipt_validation(self):
        # A synthetic complete socket recording with activity during a spoken cue.
        trace = dict(case="walk", model="fixture", completed=True, paced=True, mode="audio",
                     units=[], processed_count=915, elapsed_s=915.2,
                     rejections={"wrong-picture-211": "invalid_request"})
        words = {113: "Okay.", 436: "Seven.", 439: "Two plus two is four.",
                 903: "The circle is on the right. The code word is lobster."}
        pcm = b"\x00\x40" * 24000
        fifo = Playback()
        for i in range(1, 916):
            quiet = i <= 900 and not (111 <= i <= 125 or 431 <= i <= 454)
            image = "missing" if i == 210 else "accepted" if i <= 900 and i % 15 == 0 else "none"
            m = dict(seq=i, context_tokens=i % 400, image_status=image, listen_only=quiet,
                     sample_start=(i-1)*24000, sample_end=i*24000, text_accepted=False,
                     total_ms=100, decision_ms=80, turn_id=i if i in words else 0,
                     decision="speak" if i in words else "listen", turn_end=i in words)
            u = dict(seq=i, listen=quiet, processed=m, processed_s=i+.1, max_send_lag_ms=3)
            if i in words:
                fifo.append(i+.1, pcm)
                fifo.chunks[-1]["seq"] = i
                u["reply"] = dict(text=words[i], samples=24000, first_text_s=i+.09,
                                  done_s=i+.2, status="completed")
            if i == 437:
                u.update(caller_start_s=436.2, caller_end_s=437)
            if i == 438:
                u.update(caller_start_s=437, caller_end_s=437.9)
            trace["units"].append(u)
        data = pcm * len(words)
        trace.update(chunks=fifo.chunks, output_sha256=hashlib.sha256(data).hexdigest())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "walk.json"
            path.write_text(json.dumps(trace))
            with wave.open(str(path.with_suffix(".wav")), "wb") as w:
                w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                w.writeframes(data)
            result = review(next(rows(path)))
            self.assertFalse(result["fixture_problems"])
            self.assertTrue(all(a["correct"] for a in result["answers"]))
            self.assertEqual(result["context"]["decrease_units"], [400, 800])
            self.assertEqual(result["timing"]["last_lag_ms"], 100)
            self.assertEqual(result["interruption"]["stale_ms"], 900)
            self.assertEqual(result["interruption"]["new_sound_ms"], 1200)
            trace["units"][211]["processed"]["sample_start"] += 1
            path.write_text(json.dumps(trace))
            with self.assertRaisesRegex(ValueError, "sequence discontinuity"):
                next(rows(path))


if __name__ == "__main__":
    unittest.main()
