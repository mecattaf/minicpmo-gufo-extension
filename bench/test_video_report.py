"""Pair synthetic Gufo receipts and per-unit counters without a model or server."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import wave

from timeline import Playback
from video_report import analyze, compare, sessions, timing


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
        trace = dict(case=name, mode="audio", completed=True, paced=True, elapsed_s=16.2 if 16 in pictures else 16.1,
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
            row = dict(seq=i, listen=i <= 3, sent_s=i+.002, processed=m, processed_s=i+total/1000,
                       max_send_lag_ms=2)
            if image:
                row["image_sha256"] = f"{name}-picture-{i}"
                lines.extend([VISION, "unrelated profiler message"])
            if i == 7:
                row["caller_end_s"] = 6.9
            if i == 8:
                row["reply"] = dict(text="One", samples=240, first_text_s=8.1,
                                    done_s=8.2, status="completed",
                                    usage=dict(input_tokens=87 if image else 17, output_tokens=6))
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
        self.assertEqual((r["image_count"], r["wall_fps"], r["drain_ms"]), (4, round(4/16.1, 5), 98))
        self.assertEqual(r["end_lag_series_ms"][:3], [1100, 100, 100])
        self.assertEqual(r["outstanding_units"], [1, 2] + [1]*14)
        self.assertEqual(r["peak_outstanding_units"], 2)
        self.assertEqual(r["speak_units"], 1)
        self.assertFalse(r["turn_open_at_end"])
        self.assertIsNone(r["applied_slice_cap"])
        self.assertFalse(r["fixture_verified"])

    def test_audio_baseline_has_no_visual_statistics(self):
        path, lines = self.capture("video-base", ())
        block, = sessions(lines)
        r = analyze(path.stem, path, block)
        self.assertEqual((r["width"], r["height"], r["fps"], r["visual_per_s"]), (0, 0, 0, 0))
        self.assertEqual((r["chunks"], r["visual_per_frame"]), ([], []))
        self.assertIsNone(r["encode_ms"])
        self.assertIsNone(r["picture_step_ms"])
        self.assertEqual(r["prefill_tps"], 2125)
        self.assertEqual(r["wall_fps"], 0)
        self.assertEqual(r["peak_outstanding_units"], 1)

    def test_optional_provider_timings_match_final_profile(self):
        path, lines = self.capture("video-base", ())
        frames, = sessions(lines)
        data = json.loads(path.read_text())
        reply = data["units"][7]["reply"]
        total = frames[7]["total_ms"]
        reply["timings"] = dict(total_ms=total, first_audio_ms=total, first_text_ms=0)
        path.write_text(json.dumps(data))
        analyze(path.stem, path, frames)
        for bad in (None, {}, dict(total_ms=total + 1), dict(total_ms=total, first_text_ms=-1),
                    dict(total_ms=total, first_audio_ms=total + 1), dict(total_ms=True)):
            reply["timings"] = bad
            path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "provider timing"):
                analyze(path.stem, path, frames)

    def test_completion_and_outstanding_are_separate_from_processed(self):
        data = dict(elapsed_s=4.0, units=[
            dict(sent_s=1, processed_s=1.1, reply=dict(done_s=3.1)),
            dict(sent_s=2, processed_s=3.2), dict(sent_s=3, processed_s=3.4)])
        metrics = timing(data, 2)
        self.assertEqual(metrics["outstanding_units"], [1, 2, 3])
        self.assertEqual(metrics["end_lag_series_ms"], [2100, 1200, 400])
        self.assertEqual(metrics["peak_outstanding_units"], 3)
        self.assertEqual(metrics["mean_end_lag_ms"], 1233.33)
        self.assertEqual(metrics["wall_fps"], .5)
        data["units"][2]["sent_s"] = 1.5
        with self.assertRaisesRegex(ValueError, "send"):
            timing(data, 2)

    def test_profile_correlation_and_slice_receipts(self):
        path, lines = self.capture("video-540-1", range(1, 17))
        frames, = sessions(lines)
        trace = json.loads(path.read_text())
        for unit in trace["units"]:
            unit["processed"]["image_max_slices"] = 6
        # A streamed response records an earlier time than the native PCM profile.
        trace["units"][7]["processed"]["total_ms"] = 112.6
        trace["units"][0]["processed"]["total_ms"] += .0004
        path.write_text(json.dumps(trace))
        self.assertEqual(analyze(path.stem, path, frames, slice_cap=6)["applied_slice_cap"], 6)
        with self.assertRaisesRegex(ValueError, "slice cap"):
            analyze(path.stem, path, frames, slice_cap=1)
        bad = frames.copy()
        bad[7] = frames[7] | {"generated_tokens": 9}
        with self.assertRaisesRegex(ValueError, "usage"):
            analyze(path.stem, path, bad)
        bad = frames.copy()
        bad[0] = frames[0] | {"total_ms": 1100.02}
        with self.assertRaisesRegex(ValueError, "profile does not match"):
            analyze(path.stem, path, bad)
        trace["duplex"] = dict(image_default_slices=1, image_max_slices=6)
        path.write_text(json.dumps(trace))
        with self.assertRaisesRegex(ValueError, "slice cap"):
            analyze(path.stem, path, frames, slice_cap=6)

    def test_verify_fixture_audio_policy_and_image_bytes(self):
        from PIL import Image

        path, lines = self.capture("video-360-1", range(1, 17))
        frames, = sessions(lines)
        root = self.root / "fixtures"
        case = root / path.stem
        case.mkdir(parents=True)
        (root / "speech.json").write_text(json.dumps(dict(system="Test")))
        config = dict(output_modalities=["audio"], instructions="Test")
        trace = json.loads(path.read_text())
        trace["session_update_sha256"] = hashlib.sha256(json.dumps(config).encode()).hexdigest()
        pcm = bytes(48000)
        (case / "input.s16le").write_bytes(pcm*16)
        trace["input_sha256"] = hashlib.sha256(pcm*16).hexdigest()
        plan = []
        for i, unit in enumerate(trace["units"], 1):
            image = case / f"{i}.png"
            Image.new("L", (640, 360), i).save(image)
            unit.update(image_seq=i, image_sha256=hashlib.sha256(image.read_bytes()).hexdigest(),
                        pcm_sha256=hashlib.sha256(pcm).hexdigest())
            plan.append(dict(image=image.name, image_seq=i, listen=i <= 3))
        (case / "plan.json").write_text(json.dumps(plan))
        path.write_text(json.dumps(trace))
        self.assertTrue(analyze(path.stem, path, frames, fixtures=root)["fixture_verified"])
        (case / "input.s16le").write_bytes(bytes([1])*48000*16)
        with self.assertRaisesRegex(ValueError, "microphone"):
            analyze(path.stem, path, frames, fixtures=root)
        (case / "input.s16le").write_bytes(pcm*16)
        (root / "speech.json").write_text(json.dumps(dict(system="Different")))
        with self.assertRaisesRegex(ValueError, "session"):
            analyze(path.stem, path, frames, fixtures=root)
        (root / "speech.json").write_text(json.dumps(dict(system="Test")))
        Image.new("L", (640, 360), 0).save(image)
        with self.assertRaisesRegex(ValueError, "wrong picture"):
            analyze(path.stem, path, frames, fixtures=root)
        Image.new("L", (320, 180)).save(image)
        with self.assertRaisesRegex(ValueError, "wrong PNG dimensions"):
            analyze(path.stem, path, frames, fixtures=root)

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
        rows = compare(self.root, log, "low", build="sample-server")
        self.assertEqual([r["build"] for r in rows], ["sample-server"]*2)
        self.assertEqual([(r["height"], r["slice_cap"], r["fps"]) for r in rows],
                         [(540, 1, 1), (1080, 1, 1)])
        trace = json.loads(path.read_text())
        path.write_text(json.dumps(trace | {"input_sha256": "different"}))
        with self.assertRaisesRegex(ValueError, "microphone"):
            compare(self.root, log, "low")


if __name__ == "__main__":
    unittest.main()
