"""Offline conformance checks for the fixture clock and duplex socket recorder."""
import asyncio
import base64
from array import array
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
import wave

import socket_tools
from socket_talk import Loopback, talk
from render import buffered, immediate
from socket_report import check_wav, schedule, summarize
from timeline import Playback
from socket_replay import (
    RATE, SECOND, SILENCE, Responses, annotation, describe, digest, fixture,
    metadata, probe, processed, stream,
)


class Fixtures(unittest.TestCase):
    def test_interrupt_requires_listen_and_a_positive_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stop"
            path.mkdir()
            (path / "input.s16le").write_bytes(SILENCE)
            for entry in (dict(interrupt=True), dict(listen=False, interrupt=True)):
                (path / "plan.json").write_text(json.dumps([entry]))
                with self.assertRaises(ValueError):
                    list(fixture(path.parent, "stop"))
            (path / "plan.json").write_text('[{"listen":true,"interrupt":true}]')
            pcm, entry = next(fixture(path.parent, "stop"))
            note = annotation(1, entry)
            self.assertTrue(note["listen_only"] and note["interrupt"])
            row = describe(1, pcm, entry)
            ack = dict(sample_start=0, listen_only=True, text_accepted=False)
            with self.assertRaises(ValueError):
                metadata(ack, row)
            metadata(ack | dict(interrupt=True), row)
            self.assertNotIn("interrupt", annotation(1, dict(listen=True)))

    def test_repeat_shifts_stale_targets_but_keeps_same_pcm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "case"
            path.mkdir()
            (root / "image.png").write_bytes(b"fixture")
            (path / "plan.json").write_text(json.dumps([
                dict(image_seq=1), dict(image_seq=1, image="../image.png", text="Use the circle.")
            ]))
            (path / "input.s16le").write_bytes(b"\1" * SECOND + SILENCE)
            steps = list(fixture(root, "case", 2))
            self.assertEqual([u["image_seq"] for _, u in steps], [1, 1, 3, 3])
            self.assertEqual([p for p, _ in steps[:2]], [p for p, _ in steps[2:]])
            note = annotation(4, steps[-1][1])
            self.assertNotIn("image", note)
            self.assertEqual(note["text"], "Use the circle.")
            self.assertEqual(note["sample_start"], 3 * RATE)
            (path / "input.s16le").write_bytes(SILENCE)
            with self.assertRaises(ValueError):
                list(fixture(root, "case"))

    def test_require_timestamp_and_ack(self):
        entry = dict(listen=True, text="Ça va", image_seq=2, image=b"image")
        note = annotation(2, entry)
        self.assertEqual(note["capture_ms"], 1000)
        self.assertEqual(base64.b64decode(note["image"]), b"image")
        row = describe(2, SILENCE, entry)
        row.update(event_id=note["event_id"], capture_ms=1000)
        ack = dict(sample_start=RATE, capture_ms=1000, image_id="picture-2",
                   client_event_id="unit-2", text_accepted=True, listen_only=True)
        for key in ack:
            with self.subTest(key=key), self.assertRaises(ValueError):
                metadata(dict(ack, **{key: None}), row)
        done = dict(ack, seq=2, frame_id=2, sample_end=2 * RATE,
                    image_status="accepted", decision="listen")
        with self.assertRaises(ValueError):
            processed(done, row, "case", True)
        row["annotated_s"] = 1.1
        processed(done, row, "case", True)
        for change in (dict(seq=1), dict(image_status="missing"), dict(decision="speak")):
            with self.assertRaises(ValueError):
                processed(done | change, row, "case", True)
        processed(done | dict(image_status="disabled"), row, "case", False)

    def test_ordinary_typed_message_versus_time_bound_annotation(self):
        self.assertIsNone(annotation(1, {}))
        self.assertEqual(annotation(1, dict(text="Use."))["type"], "conversation.item.create")
        note = annotation(1, dict(text="Use.", listen=True, image_seq=1))
        self.assertEqual(note["type"], "input_audio_buffer.annotate")
        self.assertEqual(note["image_id"], "picture-1")
        self.assertNotIn("image", note)


class Replies(unittest.TestCase):
    def test_explicit_cut_keeps_playout_separate_from_server_receipt(self):
        units, chunks = [], []
        for seq in range(1, 13):
            tid = 2 if seq == 12 else 1
            done = dict(turn_id=tid, decision="speak" if seq in (8, 12) else "listen",
                        context_tokens=10*seq, turn_end=False)
            unit = dict(seq=seq, listen=seq in (9, 10), processed=done,
                        processed_s=seq+.4, interrupt=seq == 9)
            if seq in (8, 12):
                unit["reply"] = dict(text="Paris" if seq == 12 else "Five", samples=RATE)
                chunks.append(dict(seq=seq, arrival_s=seq+.15, queue_s=0, samples=RATE,
                                   sound_start_s=seq+.15, sound_end_s=seq+1.15))
            units.append(unit)
        units[8].update(caller_start_s=8.30, caller_end_s=9)
        units[9].update(caller_start_s=9, caller_end_s=9.9)
        summary = summarize(dict(case="count-cut", mode="audio", completed=True, paced=True,
                                 units=units, chunks=chunks))
        self.assertAlmostEqual(summary["interrupt_processed_ms"], 1400)
        self.assertAlmostEqual(summary["old_sound_after_hold_ms"], 1150)
        self.assertAlmostEqual(summary["stale_ms"], 850)
        self.assertAlmostEqual(summary["new_sound_ms"], 2250)
        self.assertEqual(summary["textless_on_release"], [])

    def test_resumed_turn_can_change_subject_after_quiet(self):
        units, chunks = [], []
        spoken = {7: (7.48, "Ten"), 8: (8.48, "Eleven"),
                  11: (11.44, "The capital"), 12: (12.52, " is Paris.")}
        for seq in range(1, 13):
            unit = dict(seq=seq, listen=seq in (9, 10),
                        processed=dict(turn_id=1, decision="speak" if seq in spoken else "listen",
                                       context_tokens=10*seq, turn_end=False))
            if seq in spoken:
                start, text = spoken[seq]
                unit["reply"] = dict(text=text, samples=RATE)
                chunks.append(dict(seq=seq, arrival_s=start, queue_s=0, samples=RATE,
                                   sound_start_s=start, sound_end_s=start+1))
            units.append(unit)
        units[8].update(caller_start_s=8.26, caller_end_s=9)
        units[10].update(caller_start_s=10, caller_end_s=10.89)
        trace = dict(case="count-pause", mode="audio", completed=True, paced=True,
                     units=units, chunks=chunks)
        summary = summarize(trace)
        self.assertTrue(summary["overlap_turn_resumed"])
        self.assertNotIn("stale_ms", summary)
        self.assertNotIn("new_sound_ms", summary)
        self.assertAlmostEqual(summary["last_sound_before_quiet_s"], 9.48)
        self.assertAlmostEqual(summary["first_sound_after_quiet_s"], 11.44)
        # A later real stall in the resumed speech still counts.
        self.assertAlmostEqual(summary["inserted_ms"], 80)
        self.assertEqual([g["seq"] for g in summary["empty_within_turn"]], [12])
        buffered = summarize(trace, 150)
        self.assertTrue(buffered["overlap_turn_resumed"])
        self.assertNotIn("stale_ms", buffered)
        self.assertEqual(buffered["inserted_ms"], 0)

    def test_textless_release_is_separate_from_previously_queued_audio(self):
        units, chunks = [], []
        for seq in range(1, 14):
            decision = "speak" if seq in (6, 12, 13) else "listen"
            tid = 1 if seq == 6 else 2 if seq >= 12 else 0
            done = dict(turn_id=tid, decision=decision, context_tokens=10*seq, turn_end=False)
            unit = dict(seq=seq, listen=7 <= seq <= 11, processed=done)
            if tid:
                unit["reply"] = dict(text="count" if seq == 6 else "reply" if seq == 13 else "",
                                     samples=RATE)
                chunks.append(dict(seq=seq, arrival_s=seq+.4, queue_s=0, samples=RATE,
                                   sound_start_s=seq+.4, sound_end_s=seq+1.4))
            units.append(unit)
        summary = summarize(dict(case="hold", mode="audio", completed=True, paced=True,
                                 units=units, chunks=chunks))
        self.assertTrue(summary["observed_mid_reply"])
        self.assertAlmostEqual(summary["old_sound_after_hold_ms"], 1400)
        self.assertEqual(summary["textless_on_release"], [12])
        self.assertEqual(summary["textless_signal_s"], [(12.4, 13.4)])
        # Newer providers preserve the original turn ID on the resumed tail.
        units[11]["processed"]["turn_id"] = 1
        revised = summarize(dict(case="hold", mode="audio", completed=True, paced=True,
                                 units=units, chunks=chunks))
        self.assertAlmostEqual(revised["old_sound_after_hold_ms"], 1400)
        self.assertEqual(revised["inserted_ms"], 0)

    def test_verify_wave_and_activity_offsets(self):
        pcm = SILENCE[:240] + b"\x00\x40" * 230 + SILENCE[:80]
        playback = Playback()
        playback.append(.53, pcm)
        playback.append(.54, pcm)
        trace = dict(chunks=playback.chunks, output_sha256=digest(pcm + pcm))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "output.wav"
            with wave.open(str(path), "wb") as w:
                w.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                w.writeframes(pcm + pcm)
            check_wav(trace, path)
            with self.assertRaises(ValueError):
                check_wav(trace | dict(output_sha256="wrong"), path)
            trace["chunks"][1].update(seq=2, sound_start_s=.62)
            with self.assertRaises(ValueError):
                check_wav(trace, path)

    def test_schedule_matches_actual_client_with_non_aligned_ends(self):
        playback = Playback()
        samples = array("h")
        for i, (arrival, size) in enumerate([(0, 1000), (.0201, 1501), (.14, 114),
                                             (.15, 999), (.63, 480), (.67, 1440)], 1):
            part = array("h", [i * 1000] * size)
            samples.extend(part)
            playback.append(arrival, part.tobytes())
        for reserve in (None, 0, 5, 150, 500):
            with self.subTest(reserve=reserve):
                expected = (immediate(playback.chunks, samples) if reserve is None
                            else buffered(playback.chunks, samples, reserve))
                rebuilt = array("h")
                for i, c in enumerate(schedule(playback.chunks, reserve), 1):
                    rebuilt.extend([0] * (c["start_sample"] - len(rebuilt)))
                    rebuilt.extend([i * 1000] * c["samples"])
                rebuilt.extend([0] * (len(expected) - len(rebuilt)))
                self.assertEqual(rebuilt, expected)

    def test_interruption_requires_overlap_and_a_new_turn(self):
        units, chunks = [], []
        for seq, turn, start, end in [(1, 1, 9.5, 10.5), (2, 1, 10.6, 11.6), (3, 2, 15, 16)]:
            units.append(dict(seq=seq, listen=False, processed=dict(turn_id=turn, context_tokens=seq),
                              reply=dict(samples=RATE, text=str(seq))))
            chunks.append(dict(seq=seq, arrival_s=start, queue_s=0, samples=RATE,
                               sound_start_s=start, sound_end_s=end, starved_s=.1))
        units[-1].update(caller_start_s=10.4, caller_end_s=13)
        trace = dict(case="correction", mode="audio", completed=True, paced=True,
                     units=units, chunks=chunks)
        summary = summarize(trace)
        self.assertAlmostEqual(summary["stale_ms"], 1200)
        self.assertEqual(summary["new_sound_ms"], 2000)
        self.assertEqual([t["max_empty_ms"] for t in summary["turns"]], [100, 0])
        units[-1]["caller_start_s"] = 10.55
        self.assertNotIn("stale_ms", summarize(trace))
        trace["paced"] = False
        self.assertNotIn("peak_backlog_ms", summarize(trace))

    def test_fifo_across_early_response_done(self):
        recorder = Responses("audio", None)
        for seq, now in [(1, 1.5), (2, 2.1)]:
            row = dict(seq=seq, listen=False)
            reply = dict(id=str(seq), output_modalities=["audio"])
            recorder.event(dict(type="response.created", response=reply), row, now)
            recorder.event(dict(type="response.output_audio.delta", item_id=str(seq),
                                delta=base64.b64encode(b"\x00\x20" * RATE)), row, now)
            recorder.event(dict(type="response.done", response=reply | dict(status="completed")),
                           row, now + 0.01)
            self.assertEqual(row["reply"]["samples"], RATE)
        self.assertAlmostEqual(recorder.player.chunks[1]["queue_s"], .4)
        self.assertEqual(recorder.player.chunks[1]["sound_start_s"], 2.5)

    def test_no_pcm_in_text_mode_or_while_observing(self):
        for mode, listen in [("audio", True), ("text", False)]:
            recorder = Responses(mode, None)
            unit = dict(seq=1, listen=listen)
            reply = dict(id="r", output_modalities=[mode])
            recorder.event(dict(type="response.created", response=reply), unit, 1)
            with self.assertRaises(ValueError):
                recorder.event(dict(type="response.output_audio.delta", delta="AAE="), unit, 1)
            with self.assertRaises(ValueError):
                recorder.event(dict(type="response.output_audio_transcript.delta", delta="Hi"), unit, 1)
            if mode == "text":
                for t, delta in [(1, " "), (2, "café")]:
                    recorder.event(dict(type="response.output_text.delta", delta=delta), unit, t)
                self.assertEqual(unit["reply"]["first_text_s"], 2)
                self.assertEqual(unit["reply"]["text"], " café")
            with self.assertRaises(ValueError):
                recorder.event(dict(type="response.done", response=dict(id="wrong")), unit, 1)


class ToolEvents(unittest.TestCase):
    def test_validate_call_before_correlated_mock_reply(self):
        report = dict(case="tool-correct", units=[], rejections={"tool-unknown": "invalid_request",
                                                               "tool-duplicate": "invalid_request"})
        item = dict(type="function_call", name="get_weather", call_id="tc_1",
                    arguments='{"city":"Paris"}')
        event = dict(type="response.output_item.done", item=item)
        with self.assertRaises(ValueError):
            socket_tools.record(event | {"item": item | dict(name="unexpected")}, report, 2, 2.4)
        socket_tools.record(event, report, 2, 2.4)
        with self.assertRaises(ValueError):
            socket_tools.record(event, report, 3, 3.2)
        for seq in range(3, 11):
            text = socket_tools.schedule(report, seq)
            self.assertEqual(bool(text), seq in (4, 7))
        with self.assertRaises(ValueError):
            socket_tools.verify(report)
        self.assertEqual(report["tool"]["result_seq"], 10)
        receipt = dict(type="conversation.item.created")
        for call_id in ("wrong", "tc_1", "tc_1"):
            receipt["item"] = socket_tools.output(call_id, "tool-result")["item"]
            if call_id == "wrong" or "accepted_s" in report["tool"]:
                with self.assertRaises(ValueError):
                    socket_tools.record(receipt, report, 10, 10.1)
            else:
                socket_tools.record(receipt, report, 10, 10.1)
        socket_tools.verify(report)
        report["units"] = [dict(reply=dict(text=s)) for s in ("ZXR", "948")]
        with self.assertRaises(ValueError):
            socket_tools.verify(report)


class ScriptedSocket:
    """Supply captured event shapes in order after the corresponding input."""
    def __init__(self):
        self.queue = asyncio.Queue()
        self.sent = []
        self.position = 0

    async def send(self, raw):
        msg = json.loads(raw)
        self.sent.append(msg["type"])
        kind = msg["type"]
        ack = dict(text_accepted=True, client_event_id="unit-1", capture_ms=0, listen_only=True)
        if kind == "input_audio_buffer.annotate":
            if msg["event_id"] == "duplicate":
                event = dict(type="error", error=dict(type="invalid_request_error",
                                                      code="invalid_request", event_id="duplicate"))
            else:
                event = dict(type="input_audio_buffer.annotated", sample_start=0, **ack)
        elif kind == "input_audio_buffer.append":
            data = base64.b64decode(msg["audio"])
            if len(data) != 960:
                raise ValueError("unexpected microphone packet length")
            self.position += len(data) // 2
            seq, remaining = divmod(self.position, RATE)
            if remaining:
                return
            if seq > 1 or "input_audio_buffer.annotate" not in self.sent:
                ack = dict(text_accepted=False, listen_only=False)
            event = dict(type="input_audio_buffer.processed", sample_start=(seq - 1) * RATE,
                         sample_end=self.position, seq=seq, frame_id=seq, decision="listen",
                         image_status="none", **ack)
        elif kind == "input_audio_buffer.clear":
            event = dict(type="input_audio_buffer.cleared", sample_start=self.position)
        else:
            raise ValueError(kind)
        self.queue.put_nowait(json.dumps(event))

    async def recv(self):
        return await self.queue.get()


class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_example_with_scripted_packets_and_a_late_old_reply(self):
        frames = bytearray()
        queue = asyncio.Queue()
        tone = base64.b64encode(b"\x00\x40" * 28000).decode()

        class Fake:
            async def __aiter__(self):
                while True:
                    yield json.dumps(await queue.get())

            async def send(self, message):
                e = json.loads(message)
                if e["type"] == "input_audio_buffer.clear":
                    queue.put_nowait(dict(type="input_audio_buffer.cleared", sample_start=len(frames)//2))
                    return
                if e["type"] == "input_audio_buffer.annotate":
                    if e.get("interrupt"):
                        queue.put_nowait(dict(type="response.output_audio.delta", delta=tone))
                        queue.put_nowait(dict(type="response.output_audio_transcript.delta", delta="old"))
                    self.note = e
                    return
                frames.extend(base64.b64decode(e["audio"]))
                seq, rest = divmod(len(frames), SECOND)
                if rest:
                    return
                note = getattr(self, "note", {})
                self.note = {}
                queue.put_nowait(dict(type="input_audio_buffer.processed", seq=seq,
                                       sample_start=(seq-1)*RATE, sample_end=seq*RATE,
                                       listen_only=note.get("listen_only", False),
                                       interrupt=note.get("interrupt", False),
                                       text_accepted=note.get("text") == "What was the code word?",
                                       turn_id=1 if seq < 12 else 2, turn_end=seq == 12,
                                       decision="speak" if seq in (5, 12) else "listen"))
                if seq in (5, 12):
                    queue.put_nowait(dict(type="response.output_audio.delta", delta=tone))
                    queue.put_nowait(dict(type="response.output_audio_transcript.delta",
                                          delta="Five" if seq == 5 else "Lobster"))

        sleep = asyncio.sleep
        for enabled in (False, True):
            frames.clear()
            io = Loopback(b"\x80\x20" * (14*RATE), talk.Conversation(adaptive_buffer=enabled))
            with patch("socket_talk.asyncio.sleep", lambda _: sleep(0)):
                await asyncio.wait_for(io.exercise(Fake()), 5)
            self.assertEqual(frames, io.source)
            self.assertEqual(io.report["after"], "Lobster")
            self.assertEqual(io.report["suppressed_samples"], 28000)
            self.assertEqual(io.report["reserves"], [dict(seq=5, ms=150)] if enabled else [])
            self.assertEqual(io.played[6*SECOND:11*SECOND], SILENCE * 5)

    async def test_old_client_and_recovery(self):
        args = SimpleNamespace(mode="audio", no_vision=False, fast=True, cancel=False)
        for case in ("legacy", "reject"):
            ws = ScriptedSocket()
            report = dict(units=[], rejections={})
            steps = probe(case)
            await asyncio.wait_for(stream(ws, args, case, steps, report, Responses("audio", None)), 5)
            self.assertEqual(ws.position, len(steps) * RATE)
            self.assertEqual(report["processed_count"], len(steps))
            self.assertEqual(report["chunks"], [])
            if case == "reject":
                self.assertIn("duplicate", report["rejections"])
                self.assertNotIn("event_id", report["units"][1])
            else:
                self.assertEqual(ws.sent, ["input_audio_buffer.append"] * 50 + ["input_audio_buffer.clear"])

    async def test_stale_ack_fails_immediately_and_keeps_partial_report(self):
        ws = ScriptedSocket()
        ws.queue.put_nowait(json.dumps(dict(type="input_audio_buffer.processed", seq=9,
                                            sample_start=500, sample_end=1000)))
        report = dict(units=[])
        args = SimpleNamespace(mode="audio", no_vision=False, fast=True, cancel=False)
        with self.assertRaises(ValueError):
            await asyncio.wait_for(stream(ws, args, "probe", probe("probe"), report,
                                          Responses("audio", None)), 5)
        self.assertEqual(report["processed_count"], 0)
        self.assertEqual(report["units"][0]["processed"]["seq"], 9)


if __name__ == "__main__":
    unittest.main()
