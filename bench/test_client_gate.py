"""Synthetic 20 ms frames only. No live socket, mic or player."""
import asyncio
import base64
from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from talk import Conversation, FRAME, RATE, SILENCE, options, pump, run


def tone(level):
    return level.to_bytes(2, "little", signed=True) * (FRAME // 2)


QUIET, LOUD, VOICE = tone(300), tone(-1200), tone(4000)


def feed(audio, frames):
    for frame in frames:
        sent, play = audio.tick(frame)
        if sent is not None:
            audio.before_packet()
    return play


class GateTests(unittest.TestCase):
    def test_requires_quiet_and_four_of_five_windows(self):
        audio = Conversation(interrupt_dbfs=-35)
        audio.append(VOICE * 100)
        # Five quiet windows cannot arm. An isolated click and three
        # consecutive loud windows later do not make four in five.
        frames = ([QUIET] * 10 + [LOUD] * 10 + [QUIET] * 12 +
                  [LOUD] * 2 + [QUIET] * 4 + [LOUD] * 6 + [QUIET] * 2 + [LOUD])
        self.assertEqual(feed(audio, frames), VOICE)
        self.assertIsNone(audio.interrupt_at)
        self.assertEqual(audio.tick(LOUD), (LOUD, SILENCE))
        self.assertFalse(audio.pending)
        self.assertEqual(audio.before_packet(), dict(type="input_audio_buffer.annotate",
                         sample_start=0, listen_only=True, interrupt=True))
        feed(audio, [QUIET] * 2)
        with redirect_stderr(StringIO()):
            audio.processed(dict(sample_start=0, sample_end=RATE, decision="listen",
                                 interrupt=True, listen_only=True))
        audio.append(VOICE * 100)
        self.assertEqual(feed(audio, [LOUD] * 12), VOICE)
        self.assertEqual(feed(audio, [QUIET] * 12 + [LOUD] * 8), SILENCE)
        self.assertEqual(audio.interrupt_at, RATE)

    def test_idle_onset_does_not_cut_a_later_response(self):
        audio = Conversation(interrupt_dbfs=-35)
        feed(audio, [QUIET] * 12 + [LOUD] * 8)
        audio.append(VOICE * 100)
        self.assertEqual(feed(audio, [LOUD] * 20), VOICE)
        self.assertIsNone(audio.interrupt_at)

    def test_hold_mute_and_listen_only_require_fresh_quiet(self):
        for control in ("", "m", "l"):
            with self.subTest(control=control):
                audio = Conversation(interrupt_dbfs=-35)
                audio.append(VOICE * 100)
                feed(audio, [QUIET] * 12 + [LOUD] * 6)
                audio.command(control)
                feed(audio, [LOUD] * 8 + [QUIET] * 12)
                audio.command(control)
                self.assertEqual(feed(audio, [LOUD] * 10), VOICE)
                self.assertIsNone(audio.interrupt_at)

    def test_opt_in_and_threshold(self):
        self.assertIsNone(options([]).interrupt_dbfs)
        for args in (["nan"], ["-97"], ["1"], ["-35", "--text-output"]):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                options(["--interrupt-dbfs", *args])
        for threshold in (None, -20):
            audio = Conversation(interrupt_dbfs=threshold)
            audio.append(VOICE * 100)
            self.assertEqual(feed(audio, [QUIET] * 12 + [LOUD] * 20), VOICE)
            self.assertIsNone(audio.interrupt_at)


class GateTransport(unittest.IsolatedAsyncioTestCase):
    async def test_next_available_unit_preserves_all_mic_bytes(self):
        audio = Conversation(interrupt_dbfs=-35)
        audio.append(VOICE * 100)
        audio.command("/say First")
        frames = [QUIET] * 12 + [LOUD] * 8 + [QUIET] * 12 + [LOUD] * 19
        mic, ws = asyncio.StreamReader(), AsyncMock()
        mic.feed_data(b"".join(frames))
        mic.feed_eof()
        with self.assertRaises(asyncio.IncompleteReadError):
            await pump(ws, audio, mic, None)
        events = [json.loads(c.args[0]) for c in ws.send.await_args_list]
        self.assertEqual(events[0]["text"], "First")
        self.assertEqual(events[51], dict(type="input_audio_buffer.annotate",
                         sample_start=RATE, listen_only=True, interrupt=True))
        self.assertEqual(len(events), len(frames) + 2)
        self.assertEqual([base64.b64decode(e["audio"]) for e in events if "audio" in e], frames)

    async def test_missing_capabilities_fail_before_opening_devices(self):
        for duplex in ({}, dict(unit_samples=RATE, annotations=True),
                       dict(unit_samples=8000, annotations=True, interrupt=True),
                       dict(unit_samples=RATE, annotations=False, interrupt=True)):
            connection = AsyncMock()
            connection.__aenter__.return_value.recv.return_value = json.dumps(
                dict(type="session.created", session=dict(duplex=duplex)))
            client = SimpleNamespace(connect=lambda *a, **k: connection)
            with (patch.dict(sys.modules, {"websockets.asyncio.client": client}),
                  patch("asyncio.create_subprocess_exec") as launch,
                  self.assertRaisesRegex(RuntimeError, "interrupt support")):
                await run(options(["--interrupt-dbfs", "-35"]))
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
