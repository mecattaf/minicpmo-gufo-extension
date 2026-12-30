"""Synthetic inspection replay and log pairing. No model or server required."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import wave

from detail_report import compare, profile, review
from timeline import Playback


class DetailReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "server.log"
        self.audio = self.root / "audio"
        self.text = self.root / "text"
        self.a = self.capture(self.audio, True)
        self.b = self.capture(self.text, False)
        # Later FC sessions can have unrelated inputs and even a partial tail.
        self.log.write_text("\n".join(self.a + self.b + self.a[:4]))

    def capture(self, directory, audio):
        directory.mkdir()
        player = Playback()
        samples = b"\x00\x40" * 240 if audio else b""
        data = dict(case="inspection", mode="audio" if audio else "text", model="fixture",
                    input_sha256="same", calls=[], elapsed_s=38.3, completed=True, paced=audio,
                    processed_count=38, units=[], chunks=player.chunks,
                    duplex=dict(vision=True, image_default_slices=1, image_max_slices=6, annotations=True,
                                application_events=False, tool_receipts=False, interrupt=True),
                    rejections=dict.fromkeys("zero negative excess huge fraction boolean string absent ordinary".split(),
                                             "invalid_request"))
        lines = []
        for i in range(1, 39):
            source = ("screen" if i in (1, 2, 3, 4, 20) else "changed" if i in (21, 22)
                      else "crop" if i == 5 else None)
            limit = {2: 6, 3: 6, 5: 1, 20: 1, 21: 6}.get(i)
            quiet = bool(source) or i == 6
            answer = {10: "Seven two eight four.", 26: "Perhaps 5932?"}.get(i)
            state = "accepted" if source else "missing" if i == 6 else "none"
            decision = "speak" if answer else "listen"
            start = (i-1)*24000
            total = 90 if audio else 80
            receipt = dict(seq=i, frame_id=i, turn_id=int(i > 6), sample_start=start, sample_end=start+24000,
                           listen_only=quiet, interrupt=False, text_accepted=False, image_status=state,
                           image_max_slices=(limit or 1) if source else 0, consumed_events=[], consumed_results=[],
                           decision=decision, context_tokens=i*100, total_ms=total, decision_ms=40)
            unit = dict(seq=i, start_sample=start, end_sample=start+24000, listen=quiet, processed=receipt,
                        processed_s=i+.1, sent_s=i+.001, max_send_lag_ms=1)
            if quiet:
                unit.update(annotated_s=i-.8, event_id=f"unit-{i}", image_seq=i, capture_ms=(i-1)*1000)
                receipt.update(client_event_id=unit["event_id"], image_id=f"picture-{i}",
                               capture_ms=unit["capture_ms"])
            if limit:
                unit["image_max_slices"] = limit
            if source:
                unit["image_sha256"] = hashlib.sha256(source.encode()).hexdigest()
                if i == 3:
                    lines.append("[prof] identical image index=3 slices=6")
                else:
                    chunks, tokens = (7, 444) if limit == 6 else (1, 66)
                    lines.append(f"packed image encoded in 22.50 ms by vision ({chunks} chunks, {tokens} total tokens)")
            lines.append(f"[prof] encoder index={i} VPM=23.0ms APM=12.0ms wall=23.5ms")
            if answer:
                unit.update(caller_end_s=i-.5, reply=dict(text=answer, status="completed", done_s=i+.2,
                            first_text_s=i+.1, offsets=[[len(answer), i+.1]], samples=len(samples)//2,
                            usage=dict(input_tokens=17, output_tokens=3)))
                if audio:
                    player.append(i+.2, samples)
                    player.chunks[-1]["seq"] = i
                    total = 190
            data["units"].append(unit)
            lines.append(f"[mcpmo-unit] seq={i} decision={decision} image_status={state} "
                         f"prefill_tokens=17 prefill_ms=20.000 generated_tokens=3 decode_ms=20.000 total_ms={total}.000")
        data["output_sha256"] = hashlib.sha256(samples*2).hexdigest()
        with wave.open(str(directory / "inspection.wav"), "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            wav.writeframes(samples*2)
        (directory / "inspection.json").write_text(json.dumps(data))
        return lines

    def test_pair_ignores_later_sessions_and_separates_estimates(self):
        audio, text = compare(self.log, self.audio, self.text)
        self.assertEqual(audio["units"], 38)
        self.assertEqual(audio["questions"][0]["answer_text_ms"], 600)
        self.assertEqual(audio["questions"][0]["gap_ms"], 700)
        self.assertIsNone(audio["questions"][1]["correct"])
        self.assertIsNone(audio["questions"][1]["answer_text_ms"])
        self.assertNotIn("gap_ms", text["questions"][0])
        self.assertNotIn("wall_fps", text)
        for report in audio, text:
            self.assertEqual([p["seq"] for p in report["pictures"] if p["reused_from"]], [3])
            hit = report["pictures"][2]
            self.assertIsNone(hit["encode_ms"])
            self.assertEqual((hit["reused_from"], hit["chunks"], hit["visual_tokens"]), (2, 7, 444))
            self.assertEqual(report["pictures"][5]["status"], "missing")
            self.assertEqual(report["visual_tokens"], 5*66 + 3*444)

    def test_bad_cache_or_incomplete_profile(self):
        hit = "[prof] identical image index=3 slices=6"
        changed = "\n".join(self.a)
        for alternative in ("", hit+"\n"+hit, hit.replace("=3", "=4"), hit.replace("=6", "=1"),
                            "packed image encoded in 44 ms by vision (7 chunks, 444 total tokens)"):
            with self.subTest(alternative=alternative), self.assertRaises(ValueError):
                profile(changed.replace(hit, alternative).splitlines())
        with self.assertRaises(ValueError):
            profile(self.a[:-1])
        with self.assertRaises(ValueError):
            profile(changed.replace("encoder index=20 ", "encoder index=19 ").splitlines())
        self.log.write_text("\n".join(self.a) + "\n" + "\n".join(self.b).replace("444 total", "442 total", 1))
        with self.assertRaisesRegex(ValueError, "visual counters"):
            compare(self.log, self.audio, self.text)

    def test_reject_inconsistent_receipts_or_swapped_sessions(self):
        with self.assertRaises(ValueError):
            review(self.text, "text", profile(self.a))
        path = self.audio / "inspection.json"
        original = path.read_text()
        for seq, field, value, processed in [
            (3, "image_sha256", "different", False), (20, "image_sha256", "changed", False),
            (21, "capture_ms", 0, True), (2, "image_max_slices", 1, True),
            (4, "image_max_slices", 6, True), (6, "image_status", "accepted", True),
            (3, "total_ms", 81, True), (23, "consumed_results", ["unexpected"], True),
        ]:
            data = json.loads(original)
            row = data["units"][seq-1]
            (row["processed"] if processed else row)[field] = value
            path.write_text(json.dumps(data))
            with self.subTest(seq=seq, field=field), self.assertRaises(ValueError):
                compare(self.log, self.audio, self.text)
        data = json.loads(original)
        for seq in (21, 22):
            data["units"][seq-1]["image_sha256"] = "different"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "across sessions"):
            compare(self.log, self.audio, self.text)


if __name__ == "__main__":
    unittest.main()
