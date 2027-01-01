"""Client transport tests. No network or audio devices needed."""
import asyncio
import base64
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from talk import Audio, Conversation, FRAME, RATE, SILENCE, options, pump, receive, run
from render import buffered, immediate
from array import array


class TestControls(unittest.TestCase):
    def sent(self, audio):
        events = list(audio.outbox)
        audio.outbox.clear()
        return [{k: v for k, v in e.items() if k != "event_id"} for e in events]

    def test_messages_become_items(self):
        audio = Conversation(features=dict(images=True, system_messages=True))
        audio.command("/say Use Café A")
        audio.command("/note The job finished")
        with TemporaryDirectory() as folder:
            file = Path(folder) / "screen.png"
            file.write_bytes(b"png")
            audio.command(f"/look {file}")
            file.write_bytes(bytes(3 * 2**20 + 1))
            for bad in (file, file.with_suffix(".webp")):
                with self.assertRaises(ValueError):
                    audio.command(f"/look {bad}")
        self.assertEqual(len({e["event_id"] for e in audio.outbox}), 3)
        items = [e["item"] for e in self.sent(audio)]
        self.assertEqual([i["role"] for i in items], ["user", "system", "user"])
        self.assertEqual([i["content"] for i in items], [
            [dict(type="input_text", text="Use Café A")], [dict(type="input_text", text="The job finished")],
            [dict(type="input_image", image_url="data:image/png;base64,cG5n", detail="high")]])

    def test_features_gate_notes_and_pictures(self):
        audio = Conversation()
        for command in ("/note x", "/look x.png", "l", "/say"):
            with self.assertRaises(ValueError):
                audio.command(command)
        self.assertFalse(audio.outbox)

    def test_interrupt_drops_the_open_reply_only(self):
        audio = Conversation()
        def chunk(response, byte):
            return dict(type="response.output_audio.delta", response_id=response,
                        delta=base64.b64encode(bytes([byte]) * FRAME).decode())
        audio.received(dict(type="response.created", response=dict(id="r1")))
        audio.received(chunk("r1", 1))
        audio.command("x")
        self.assertFalse(audio.pending)
        self.assertEqual(self.sent(audio), [dict(type="response.cancel")])
        audio.received(chunk("r1", 2))
        self.assertFalse(audio.pending)
        audio.received(dict(type="response.done", response=dict(status="cancelled")))
        audio.received(dict(type="response.created", response=dict(id="r2")))
        audio.received(chunk("r2", 3))
        self.assertEqual(audio.pending, bytes([3]) * FRAME)
        # A reply that yields to the caller takes its queued speech with it.
        audio.received(dict(type="response.done", response=dict(status="cancelled")))
        self.assertFalse(audio.pending)

    def test_refused_message_does_not_end_the_call(self):
        audio = Conversation()
        with redirect_stderr(StringIO()) as err:
            audio.received(dict(type="error", error=dict(message="no room", event_id="talk_1")))
        self.assertIn("no room", err.getvalue())
        with self.assertRaises(RuntimeError):
            audio.received(dict(type="error", error=dict(message="broken")))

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


class LiveControls(unittest.IsolatedAsyncioTestCase):
    async def test_events_go_out_during_a_hold(self):
        audio = Conversation()
        audio.command("")
        audio.command("/say Hi")
        mic, ws = asyncio.StreamReader(), AsyncMock()
        mic.feed_data(SILENCE * 2)
        mic.feed_eof()
        with self.assertRaises(asyncio.IncompleteReadError):
            await pump(ws, audio, mic, None)
        sent = [json.loads(call.args[0]) for call in ws.send.await_args_list]
        self.assertEqual([e["type"] for e in sent], ["conversation.item.create"])

    async def test_failed_response_after_text(self):
        audio = Conversation()
        ws = AsyncMock()
        failure = dict(status="failed", status_details=dict(error=dict(message="synthesis failed")))
        ws.__aiter__.return_value = [
            json.dumps(dict(type="response.done", response=dict(status="cancelled"))),
            json.dumps(dict(type="response.output_audio_transcript.delta", delta="Early words")),
            json.dumps(dict(type="response.done", response=failure)),
        ]
        with redirect_stdout(StringIO()) as out, self.assertRaisesRegex(
                RuntimeError, "Gufo response failed: synthesis failed"):
            await receive(ws, audio)
        self.assertEqual(out.getvalue(), "Early words")

    async def test_text_mode_opens_only_the_microphone(self):
        ws = AsyncMock()
        ws.recv.side_effect = [json.dumps(dict(type="session.created", session=dict(duplex={"unit_samples": RATE}))),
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
