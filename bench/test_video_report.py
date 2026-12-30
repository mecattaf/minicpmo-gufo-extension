"""Pair synthetic Gufo receipts and per-unit counters without a model or server."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import wave

from timeline import Playback
from video_report import analyze, compare, sessions


VISION = ("encode_image_with_vision_chunks: packed image encoded in   40.25 ms "
          "by vision (1 chunks, 66 total tokens, grid: 0x0)")


class VideoReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def capture(self, name, pictures):
        # A short audible reply in unit 8 exercises receipts.record and WAV verification.
        pcm = b"\x00\x40" * 240
        fifo = Playback()
        fifo.append(8.2, pcm)
        fifo.chunks[0]["seq"] = 8
        trace = dict(case=name, mode="audio", completed=True, paced=True, elapsed_s=16.1,
                     model="fixture", input_sha256="mic", session_update_sha256="settings",
                     units=[], processed_count=16, chunks=fifo.chunks,
                     output_sha256=hashlib.sha256(pcm).hexdigest())
        lines = ["loading model"]
        for i in range(1, 17):
            image = i in pictures
            status = "accepted" if image else "none"
            decision = "speak" if i == 8 else "listen"
            total = (1100 if i == 1 else 200) if image else 100
            m = dict(seq=i, sample_start=(i-1)*24000, sample_end=i*24000,
                     decision=decision, image_status=status, context_tokens=100+20*i,
                     listen_only=i <= 3, text_accepted=False, turn_id=int(i >= 8),
                     decision_ms=50, total_ms=total)
            row = dict(seq=i, listen=i <= 3, processed=m, processed_s=i+total/1000,
                       max_send_lag_ms=2)
            if image:
                row["image_sha256"] = f"{name}-picture-{i}"
                lines.extend([VISION, "unrelated profiler message"])
            if i == 7:
                row["caller_end_s"] = 6.9
            if i == 8:
                row["reply"] = dict(text="One", samples=240, first_text_s=8.1,
                                    done_s=8.2, status="completed")
            trace["units"].append(row)
            generated, decode = (0, 0) if i <= 3 else (6, 80) if i == 8 else (1, 20)
            lines.append(f"[mcpmo-unit] seq={i} decision={decision} image_status={status} "
                         f"prefill_tokens={87 if image else 17} prefill_ms={20 if image else 8}.000 "
                         f"generated_tokens={generated} decode_ms={decode}.000 total_ms={total}.000")
        path = self.root / f"{name}.json"
        path.write_text(json.dumps(trace))
        with wave.open(str(path.with_suffix(".wav")), "wb") as stream:
            stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            stream.writeframes(pcm)
        return path, lines

    def test_sparse_frames_and_weighted_evaluation_rates(self):
        path, lines = self.capture("video-720-4", (1, 5, 9, 13))
        block, = sessions(lines)
        r = analyze(path.stem, path, block)
        self.assertEqual((r["width"], r["height"], r["fps"]), (1280, 720, .25))
        self.assertEqual((r["chunks"], r["visual_per_frame"], r["visual_per_s"]), ([1], [66], 16.5))
        self.assertEqual(r["encode_ms"], [40.25]*3)
        self.assertEqual(r["picture_step_ms"], [200, 1100, 1100])
        self.assertEqual((r["mean_step_ms"], r["over_budget"], r["context_per_s"]), (181.25, 1, 20))
        # Ratios of sums include audio-only units and allow individual zero-decode units.
        self.assertEqual((r["prefill_tokens"], r["prefill_ms"], r["prefill_tps"]), (552, 176, 3136.36))
        self.assertEqual((r["decode_tokens"], r["decode_ms"], r["decode_tps"]), (18, 320, 56.25))
        self.assertEqual((r["first_signal_s"], r["gap_ms"]), (8.2, 1300))

    def test_audio_baseline_has_no_visual_statistics(self):
        path, lines = self.capture("video-base", ())
        block, = sessions(lines)
        r = analyze(path.stem, path, block)
        self.assertEqual((r["width"], r["height"], r["fps"], r["visual_per_s"]), (0, 0, 0, 0))
        self.assertEqual((r["chunks"], r["visual_per_frame"]), ([], []))
        self.assertIsNone(r["encode_ms"])
        self.assertIsNone(r["picture_step_ms"])
        self.assertEqual(r["prefill_tps"], 2125)

    def test_incomplete_or_ambiguous_log(self):
        path, lines = self.capture("video-720-2", range(1, 17, 2))
        broken = {
            "missing encoder": lines[2:],
            "duplicate encoder": [VISION, *lines],
            "dangling encoder": [*lines, VISION],
            "missing unit": [line for line in lines if "seq=2 " not in line],
        }
        for reason, damaged in broken.items():
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                list(sessions(damaged))
        short, = sessions(lines[:-1])
        with self.assertRaisesRegex(ValueError, "16 paced units"):
            analyze(path.stem, path, short)

    def test_pacing_and_sample_clock(self):
        path, lines = self.capture("video-base", ())
        block, = sessions(lines)
        trace = json.loads(path.read_text())
        path.write_text(json.dumps(trace | {"paced": False}))
        with self.assertRaisesRegex(ValueError, "16 paced units"):
            analyze(path.stem, path, block)
        trace["units"][2]["processed"]["sample_start"] += 1
        path.write_text(json.dumps(trace))
        with self.assertRaisesRegex(ValueError, "sequence discontinuity"):
            analyze(path.stem, path, block)

    def test_receipt_mismatch_and_absent_counters(self):
        path, lines = self.capture("video-base", ())
        block, = sessions(lines)
        for field, value in (("seq", 2), ("decision", "speak"), ("image_status", "accepted")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "profile does not match"):
                analyze(path.stem, path, [block[0] | {field: value}, *block[1:]])
        for field in ("prefill_tokens", "prefill_ms", "generated_tokens", "decode_ms"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "evaluation counters"):
                analyze(path.stem, path, [frame | {field: 0} for frame in block])

    def test_wrong_cadence_and_repeated_frame(self):
        path, lines = self.capture("video-1080-4", (2, 6, 10, 14))
        with self.assertRaisesRegex(ValueError, "scheduled frame"):
            analyze(path.stem, path, next(sessions(lines)))
        path, lines = self.capture("video-1080-4", (1, 5, 9, 13))
        trace = json.loads(path.read_text())
        trace["units"][4]["image_sha256"] = trace["units"][0]["image_sha256"]
        path.write_text(json.dumps(trace))
        with self.assertRaisesRegex(ValueError, "unique frames"):
            analyze(path.stem, path, next(sessions(lines)))

    def test_session_boundaries_and_shared_input(self):
        _, first = self.capture("video-540-1", range(1, 17))
        path, second = self.capture("video-1080-1", range(1, 17))
        log = self.root / "server.log"
        log.write_text("\n".join(first))
        with self.assertRaises(ValueError):
            compare(self.root, log, "low")
        log.write_text("\n".join(first + second))
        rows = compare(self.root, log, "low")
        self.assertEqual([(r["height"], r["slice_cap"], r["fps"]) for r in rows],
                         [(540, 1, 1), (1080, 1, 1)])
        trace = json.loads(path.read_text())
        path.write_text(json.dumps(trace | {"input_sha256": "different"}))
        with self.assertRaisesRegex(ValueError, "microphone"):
            compare(self.root, log, "low")


if __name__ == "__main__":
    unittest.main()
