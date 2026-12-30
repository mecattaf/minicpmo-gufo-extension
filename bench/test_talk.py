"""Client transport tests. No network or audio devices needed."""
import asyncio
import base64
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from talk import Audio, Conversation, FRAME, RATE, SILENCE, options, pump, receive, run
from render import buffered, immediate
from playout import replay, summary
from array import array


class TestControls(unittest.TestCase):
    def test_quiet_and_message_share_one_unit(self):
        audio = Conversation()
        audio.command("l")
        audio.command("/say Use Café A")
        self.assertEqual(audio.before_packet(), dict(type="input_audio_buffer.annotate",
                         sample_start=0, listen_only=True, text="Use Café A"))
        audio.command("/say Next")
        with self.assertRaises(ValueError):
            audio.command("/say Overwrite")
        audio.command("l")
        for _ in range(49):
            self.assertIsNone(audio.before_packet())
        self.assertEqual(audio.before_packet(), dict(type="input_audio_buffer.annotate",
                         sample_start=RATE, listen_only=False, text="Next"))
        for bad in ("/say ", "/say \0", "/say " + "é" * 1025):
            with self.assertRaises(ValueError):
                audio.command(bad)
        audio.command("/say " + "é" * 1024)

    def test_interrupt_waits_for_next_free_unit(self):
        audio = Conversation()
        audio.command("l")
        audio.before_packet()
        audio.append(SILENCE * 4)
        audio.command("x")
        self.assertFalse(audio.pending)
        self.assertEqual(audio.interrupt_at, RATE)
        audio.command("l")
        for _ in range(49):
            self.assertIsNone(audio.before_packet())
        self.assertEqual(audio.before_packet(), dict(type="input_audio_buffer.annotate",
                         sample_start=RATE, listen_only=True, interrupt=True))
        audio.processed(dict(sample_start=0, sample_end=RATE))
        self.assertEqual(audio.interrupt_at, RATE)
        for _ in range(49):
            audio.before_packet()
        with self.assertRaisesRegex(RuntimeError, "did not confirm"):
            audio.processed(dict(sample_start=RATE, sample_end=2 * RATE, interrupt=False))

    def test_legacy_controls(self):
        audio = Conversation(annotations=False)
        for command in ("x", "l", "/say test"):
            with self.assertRaises(ValueError):
                audio.command(command)
        for command in ("d", "m", ""):
            audio.command(command)
        self.assertTrue(audio.ducked and audio.muted and audio.paused)
        self.assertEqual(audio.tick(SILENCE), (None, SILENCE))
        self.assertEqual(audio.position, 0)
        audio.command("")
        for _ in range(300):  # Legacy servers never send processed receipts.
            self.assertIsNone(audio.before_packet())
        self.assertEqual(audio.position, 6 * RATE)

    def test_processed_clock_advances_through_silence(self):
        audio = Conversation(text_output=True)
        for second in range(12):
            for _ in range(50):
                self.assertIsNone(audio.before_packet())
            audio.processed(dict(sample_start=second * RATE, sample_end=(second + 1) * RATE,
                                 decision="listen"))
        for end in (None, 12 * RATE, 13 * RATE, 14 * RATE):
            with self.assertRaisesRegex(RuntimeError, "sample_end.*Reconnect"):
                audio.processed(dict(sample_end=end))

    def test_duck_fades_without_skipping_audio_or_altering_mic(self):
        audio = Audio(duck_db=20)
        mic = bytes([27]) * FRAME
        tone = array("h", [24000] * (FRAME // 2)).tobytes()
        extremes = array("h", [-32768, 32767] * (FRAME // 4)).tobytes()
        tail = bytes([9]) * FRAME
        audio.append(tone + tone + extremes + tone + tail)
        self.assertEqual(audio.tick(mic), (mic, tone))
        audio.ducked = True
        sent, down = audio.tick(mic)
        self.assertEqual(sent, mic)
        self.assertEqual(array("h", down).tolist(), list(range(23955, 2399, -45)))
        self.assertEqual(audio.pending, extremes + tone + tail)
        quiet = array("h", [-3277, 3277] * (FRAME // 4)).tobytes()
        self.assertEqual(audio.tick(mic), (mic, quiet))
        audio.ducked = False
        sent, up = audio.tick(mic)
        self.assertEqual(sent, mic)
        self.assertEqual(array("h", up).tolist(), list(range(2445, 24001, 45)))
        self.assertEqual(audio.tick(mic), (mic, tail))
        self.assertFalse(audio.pending)

    def test_duck_independent_of_hold_mute_and_buffer(self):
        audio = Audio(20)
        tone = array("h", [10000] * (FRAME // 2)).tobytes()
        audio.append(tone)
        audio.paused = audio.ducked = True
        self.assertEqual(audio.tick(tone), (None, SILENCE))
        self.assertEqual(audio.pending, SILENCE + tone)
        audio.paused = False
        self.assertEqual(audio.tick(tone), (tone, SILENCE))
        audio.muted = True
        quiet = array("h", [2512] * (FRAME // 2)).tobytes()
        self.assertEqual(audio.tick(tone), (SILENCE, quiet))
        audio.ducked = audio.muted = False
        self.assertEqual(audio.tick(tone), (tone, SILENCE))
        audio.append(tone)
        self.assertEqual(audio.tick(tone), (tone, SILENCE))
        self.assertEqual(audio.tick(tone), (tone, tone))

    def test_midword_pause(self):
        audio = Audio()
        a, b = bytes([12]) * FRAME, bytes([13]) * FRAME
        audio.append(a + b)
        self.assertEqual(audio.tick(a), (a, a))
        audio.paused = True
        audio.append(a)  # a reply that was in flight at pause
        for _ in range(500):
            self.assertEqual(audio.tick(b), (None, SILENCE))
        audio.paused = False
        self.assertEqual(audio.tick(a), (a, b))
        self.assertEqual(audio.tick(a), (a, a))
        self.assertEqual(audio.tick(a), (a, SILENCE))

    def test_mute_and_buffer(self):
        audio = Audio(30)
        tone = bytes([1]) * FRAME
        audio.muted = True
        audio.append(tone)
        audio.append(tone)
        self.assertEqual(audio.tick(tone), (SILENCE, SILENCE))
        self.assertEqual(audio.tick(tone), (SILENCE, SILENCE[:FRAME//2] + tone[:FRAME//2]))
        audio.muted = False
        self.assertEqual(audio.tick(tone), (tone, tone))

    def test_render_delayed_second_chunk(self):
        chunks = [dict(arrival_s=0, samples=480), dict(arrival_s=0.04, samples=480)]
        reply = array("h", [20] * 480 + [80] * 480)
        gap = array("h", [0] * 480)
        self.assertEqual(immediate(chunks, reply), reply[:480] + gap + reply[480:])
        self.assertEqual(buffered(chunks, reply, 40), gap + gap + reply)

    def test_bad_reply(self):
        audio = Audio()
        with self.assertRaises(ValueError):
            audio.append(b"1")
        with self.assertRaises(RuntimeError):
            audio.append(bytes(6 * 48000))


class AdaptivePlayback(unittest.TestCase):
    tone = bytes([7]) * FRAME

    def setUp(self):
        self.audio = Conversation(adaptive_buffer=True)

    def unit(self, turn, lag=500, **fields):
        start = self.audio.processed_end
        self.audio.position = start + RATE + lag * 24 - FRAME // 2
        event = dict(sample_start=start, sample_end=start+RATE, turn_id=turn,
                     turn_end=False, decision="speak")
        self.audio.processed(event | fields)

    def expect(self, ms, pcm=None):
        pcm = self.tone if pcm is None else pcm
        self.audio.append(pcm)
        self.assertEqual(self.audio.pending, bytes(ms * 48) + pcm)
        self.audio.pending.clear()  # Deliberately drain between packets.

    def test_only_first_delta_can_prefill_and_each_unit_contributes_once(self):
        self.unit(1)
        self.expect(0, b"")
        self.expect(150)
        self.expect(0)
        self.unit(1, 560)
        self.expect(0)  # Starving mid-turn never adds another reserve.
        self.unit(2, 480)
        self.expect(100)
        self.unit(3, 820)
        self.expect(40)
        self.unit(4, 200)
        self.expect(150)
        self.assertEqual(self.audio.reserve.recent, [24*x for x in (560, 480, 820, 200)])

    def test_silence_gates_and_final_samples_never_need_padding(self):
        self.unit(0, decision="listen")
        self.unit(0, decision="listen")
        self.unit(1)
        self.expect(0, SILENCE)
        self.assertEqual(self.audio.reserve.recent, [])
        self.unit(2, turn_end=True)
        self.expect(0, b"\x00\x40")
        self.unit(3, decision="listen", listen_only=True)
        self.assertFalse(self.audio.pending)
        self.unit(3)
        self.expect(40)
        self.unit(3, decision="listen", listen_only=True)
        self.unit(3)
        self.expect(40)  # Same turn resumed after forced listening.

    def test_pause_queue_and_interrupt(self):
        self.audio.command("")
        self.unit(1)
        self.audio.append(self.tone)
        self.assertEqual(self.audio.tick(self.tone), (None, SILENCE))
        self.audio.command("")
        self.assertEqual(self.audio.tick(self.tone), (self.tone, self.tone))
        self.unit(2)
        self.audio.append(self.tone)
        self.unit(3)
        self.audio.append(self.tone)
        self.assertEqual(self.audio.pending, bytes(150*48) + self.tone*2)
        self.audio.command("x")
        self.assertFalse(self.audio.pending)
        self.assertEqual(self.audio.tick(self.tone), (self.tone, SILENCE))
        with redirect_stderr(StringIO()):
            self.unit(3, decision="listen", interrupt=True, listen_only=True)
        self.assertIsNone(self.audio.interrupt_at)
        self.unit(4, turn_end=True)
        self.expect(0)

    def test_opt_in_and_explicit_fixed_reserve(self):
        self.assertFalse(options([]).adaptive_buffer)
        self.assertTrue(options(["--adaptive-buffer"]).adaptive_buffer)
        for conflict in (["--buffer-ms", "0"], ["--text-output"]):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                options(["--adaptive-buffer"] + conflict)
        with self.assertRaises(RuntimeError):
            Conversation(adaptive_buffer=True, annotations=False)
        self.audio = Conversation(buffer_ms=150)
        self.unit(1)
        self.expect(150)
        self.unit(1, turn_end=True)
        self.expect(150)

    def test_paced_replay_preserves_final_sample_and_does_not_refill(self):
        trace = dict(completed=True, paced=True, mode="audio", units=[], chunks=[])
        for seq, turn, stamp, n in [(1, 1, 1.4, RATE), (2, 1, 2.58, 40),
                                     (3, 0, 3.1, 0), (4, 2, 4.12, 1)]:
            event = dict(sample_start=(seq-1)*RATE, sample_end=seq*RATE, turn_id=turn,
                         listen_only=not turn, turn_end=seq in (2, 4),
                         decision="speak" if turn else "listen")
            trace["units"].append(dict(seq=seq, processed=event, processed_s=seq+.05))
            if n:
                trace["chunks"].append(dict(seq=seq, arrival_s=stamp, samples=n))
        samples = array("h", [1234] * RATE + [2345] * 40 + [3072])
        row = {}
        for name, config in (("zero", {}), ("fixed150", dict(fixed=150)), ("adaptive", dict(adaptive=True))):
            row[name], played = replay(trace, samples, **config)
            self.assertEqual(array("h", filter(None, played)), samples)
        self.assertEqual(summary([row], "zero")["total_gap_ms"], 180)
        self.assertEqual(summary([row], "fixed150")["total_gap_ms"], 180)
        adaptive = summary([row], "adaptive")
        self.assertEqual(adaptive["total_gap_ms"], 30)
        self.assertEqual(adaptive["mean_added_ms"], 75)
        self.assertEqual(adaptive["later_median_added_ms"], 0)
        trace["paced"] = False
        with self.assertRaises(ValueError):
            replay(trace, samples, adaptive=True)


class LiveControls(unittest.IsolatedAsyncioTestCase):
    async def test_stalled_receipts_stop_before_sending_more_audio(self):
        audio = Conversation()
        mic, ws = asyncio.StreamReader(), AsyncMock()
        frames = [bytes([i]) * FRAME for i in range(251)]
        mic.feed_data(b"".join(frames))
        mic.feed_eof()
        with self.assertRaisesRegex(RuntimeError, "Five seconds of microphone input.*Reconnect"):
            await pump(ws, audio, mic, None)
        self.assertEqual(audio.position, 5 * RATE)
        sent = [base64.b64decode(json.loads(call.args[0])["audio"])
                for call in ws.send.await_args_list]
        self.assertEqual(sent, frames[:250])

    async def test_failed_response_after_text_and_during_interrupt(self):
        for interrupt in (False, True):
            audio = Conversation()
            ws = AsyncMock()
            if interrupt:
                audio.command("x")
            failure = dict(status="failed", status_details=dict(error=dict(message="synthesis failed")))
            ws.__aiter__.return_value = [
                json.dumps(dict(type="response.done", response=dict(status="cancelled"))),
                json.dumps(dict(type="response.output_audio_transcript.delta", delta="Early words")),
                json.dumps(dict(type="response.done", response=failure)),
            ]
            with redirect_stdout(StringIO()) as out, self.assertRaisesRegex(
                    RuntimeError, "Gufo response failed: synthesis failed"):
                await receive(ws, audio)
            self.assertEqual(out.getvalue(), "" if interrupt else "Early words")

    async def test_interrupt_last_packet_and_ignore_in_flight_output(self):
        audio = Conversation()
        for _ in range(49):
            audio.before_packet()
        stale = bytes([7]) * FRAME
        fresh = bytes([8]) * FRAME
        audio.append(stale)
        audio.command("x")
        self.assertFalse(audio.pending)
        mic, ws = asyncio.StreamReader(), AsyncMock()
        mic.feed_data(fresh + stale)
        mic.feed_eof()
        with self.assertRaises(asyncio.IncompleteReadError):
            await pump(ws, audio, mic, None)
        note, last, first = [json.loads(c.args[0]) for c in ws.send.await_args_list]
        self.assertEqual(note["sample_start"], 0)
        self.assertTrue(note["interrupt"])
        self.assertEqual(base64.b64decode(last["audio"]), fresh)
        self.assertEqual(base64.b64decode(first["audio"]), stale)

        def chunk(data):
            return dict(type="response.output_audio.delta", delta=base64.b64encode(data).decode())

        def text(value):
            return dict(type="response.output_audio_transcript.delta", delta=value)

        async def events():
            for event in (chunk(stale), text("old"), dict(type="input_audio_buffer.annotated"),
                          chunk(stale), dict(type="input_audio_buffer.processed", sample_start=0, sample_end=RATE,
                                             interrupt=True, listen_only=True, decision="listen"),
                          chunk(fresh), text("new")):
                yield json.dumps(event)
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            await receive(events(), audio)
        self.assertEqual(audio.pending, fresh)
        self.assertEqual(out.getvalue(), "new")
        self.assertIsNone(audio.interrupt_at)

    async def test_text_mode_opens_only_the_microphone(self):
        ws = AsyncMock()
        ws.recv.side_effect = [json.dumps(dict(type="session.created", session={})),
                               json.dumps(dict(type="session.updated", session={"output_modalities": ["text"]}))]
        ws.__aiter__.return_value = [json.dumps(dict(type="response.output_text.delta", delta="Four"))]
        connection = AsyncMock()
        connection.__aenter__.return_value = ws
        client = SimpleNamespace(connect=lambda *a, **k: connection)
        mic = SimpleNamespace(stdout=asyncio.StreamReader(), returncode=0, wait=AsyncMock())
        args = options(["--url", "ws://example.invalid", "--text-output"])
        with (patch.dict(sys.modules, {"websockets.asyncio.client": client}),
              patch("talk.controls", lambda _: asyncio.sleep(10)),
              patch("asyncio.create_subprocess_exec", AsyncMock(return_value=mic)) as launch,
              redirect_stdout(StringIO()) as out):
            await asyncio.wait_for(run(args), 1)
        self.assertEqual(out.getvalue(), "Four")
        self.assertEqual(launch.await_count, 1)
        self.assertEqual(launch.await_args.args[0], "pw-record")
        self.assertEqual(json.loads(ws.send.await_args.args[0])["session"]["output_modalities"], ["text"])


if __name__ == "__main__":
    unittest.main()
