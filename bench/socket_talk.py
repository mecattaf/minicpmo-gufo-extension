#!/usr/bin/env python3
"""Replay the actual talk.py controls on a Gufo socket with in-memory PCM devices."""
import argparse
import asyncio
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import time
import wave

from socket_replay import SECOND, check, digest, receive, send
from timeline import bounds

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import talk


class Loopback:
    """Provide one 20 ms microphone frame and record one speaker frame per tick."""
    def __init__(self, source, audio):
        self.source = source
        self.audio = audio
        self.played = bytearray()
        self.transcript = StringIO()
        self.start = time.monotonic()
        self.report = dict(input_sha256=digest(source), processed=0, suppressed_samples=0,
                           adaptive_buffer=audio.reserve is not None, reserves=[],
                           attenuated_frames=0, restored_frames=0, max_lag_ms=0)

    async def readexactly(self, size):
        pos = len(self.played)
        if pos == len(self.source):
            raise asyncio.IncompleteReadError(b"", size)
        due = self.start + (pos + size) / SECOND
        await asyncio.sleep(max(0, due - time.monotonic()))
        r, a = self.report, self.audio
        r["max_lag_ms"] = max(r["max_lag_ms"], 1000 * (time.monotonic() - due))
        self.original = bytes(a.pending[:size]).ljust(size, b"\0")
        # Start ducking on real PCM. Leave time to restore before the cut.
        if pos < 6 * SECOND:
            if "duck_frame" not in r and bounds(self.original):
                r["duck_frame"] = pos // size
                a.command("d")
            elif a.ducked and pos // size == r["duck_frame"] + 15:
                a.command("d")
                r["restore_frame"] = pos // size
        elif pos == 6 * SECOND:
            r["queued_before_cut"] = len(a.pending) // 2
            r["cut_s"] = time.monotonic() - self.start
            r["before"] = self.transcript.getvalue()
            a.command("x")
            a.command("l")
            if a.pending:
                raise ValueError("x failed to flush playback")
        elif pos == 11 * SECOND:
            a.command("l")
            a.command("/say What was the code word?")
        return self.source[pos:pos+size]

    def write(self, frame):
        pos = len(self.played)
        r = self.report
        if pos < 6 * SECOND and bounds(self.original):
            # Compare steady gain frames, leaving both ramps to test_talk.py.
            i = pos // talk.FRAME
            if self.audio.ducked and i > r["duck_frame"]:
                gain = 10 ** (-self.audio.duck_db / 20)
                expected = talk.SAMPLES.pack(*(round(x * gain) for x in talk.SAMPLES.unpack(self.original)))
                if frame != expected:
                    raise ValueError("unexpected ducked gain")
                r["attenuated_frames"] += 1
            elif i > r.get("restore_frame", i):
                if frame != self.original:
                    raise ValueError("playback was not restored")
                r["restored_frames"] += 1
        if (6 * SECOND <= pos < 11 * SECOND or self.audio.interrupt_at is not None) and any(frame):
            raise ValueError("audio leaked across interruption")
        self.played.extend(frame)

    async def drain(self):
        pass

    async def events(self, ws):
        r = self.report
        async for message in ws:
            event = json.loads(message)
            kind = event["type"]
            if kind == "input_audio_buffer.cleared":
                check(event, sample_start=len(self.source) // 2)
                return
            if kind == "input_audio_buffer.processed":
                r["processed"] += 1
                seq = r["processed"]
                check(event, seq=seq, sample_start=(seq-1)*talk.RATE, sample_end=seq*talk.RATE,
                      listen_only=7 <= seq <= 11, text_accepted=seq == 12)
                if 7 <= seq <= 11:
                    check(event, decision="listen")
                if seq == 7:
                    check(event, interrupt=True)
                    r["cut_to_processed_ms"] = 1000 * (time.monotonic() - self.start - r["cut_s"])
            if kind == "response.output_audio.delta":
                pcm_bytes = len(base64.b64decode(event["delta"]))
                if self.audio.interrupt_at is not None:
                    r["suppressed_samples"] += pcm_bytes // 2
                before = len(self.audio.pending)
            yield message
            if kind == "response.output_audio.delta" and self.audio.interrupt_at is None:
                # The real receiver appends synchronously before requesting
                # the next event. Count only padding that reached the queue.
                extra = len(self.audio.pending) - before - pcm_bytes
                if extra:
                    r["reserves"].append(dict(seq=r["processed"], ms=extra / 48))
        raise ValueError("socket closed before drain")

    async def exercise(self, ws):
        async def caller():
            try:
                await talk.pump(ws, self.audio, self, self)
            except asyncio.IncompleteReadError:
                if len(self.played) != len(self.source):
                    raise
            await send(ws, {"type": "input_audio_buffer.clear"})

        with redirect_stdout(self.transcript):
            async with asyncio.TaskGroup() as group:
                group.create_task(talk.receive(self.events(ws), self.audio))
                group.create_task(caller())
        r = self.report
        check(r, processed=len(self.source) // SECOND)
        r["after"] = self.transcript.getvalue()[len(r["before"]):]
        r["output_sha256"] = digest(self.played)
        r["lobster"] = "lobster" in r["after"].lower()
        activity = bounds(self.played[11*SECOND:])
        if not activity or self.audio.interrupt_at is not None:
            raise ValueError("no playback resumed after interruption")
        r["new_sound_s"] = 11 + activity[0]
        if not (r["attenuated_frames"] and r["restored_frames"] and
                (r["queued_before_cut"] or r["suppressed_samples"])):
            raise ValueError("missed the speaking turn during duck, restore or interrupt")


async def run(args):
    from websockets.asyncio.client import connect
    raw = (args.fixtures / "stop" / "input.s16le").read_bytes()
    if len(raw) != 21 * SECOND:
        raise ValueError("expected the 21 s stop fixture")
    # Keep the spoken count and lobster cue. Replace the spoken question with /say.
    source = raw[:11*SECOND].ljust(len(raw), b"\0")
    policy = json.loads((args.fixtures / "speech.json").read_text())["system"]
    args.out.mkdir(parents=True)
    async with connect(args.url, open_timeout=120, proxy=None) as ws:
        welcome = await receive(ws)
        check(welcome, type="session.created")
        session = welcome["session"]
        check(session["duplex"], annotations=True, unit_samples=talk.RATE)
        await send(ws, dict(type="session.update", session={"instructions": policy}))
        check(await receive(ws), type="session.updated")
        io = Loopback(source, talk.Conversation(adaptive_buffer=args.adaptive_buffer))
        io.report.update(model=session["model"], completed=False)
        try:
            await asyncio.wait_for(io.exercise(ws), 90)
            io.report["completed"] = True
        finally:
            with wave.open(str(args.out / "played.wav"), "wb") as w:
                w.setparams((1, 2, talk.RATE, 0, "NONE", "not compressed"))
                w.writeframes(io.played)
            summary = json.dumps(io.report, ensure_ascii=False, indent=2)
            (args.out / "controls.json").write_text(summary + "\n")
            print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--adaptive-buffer", action="store_true", help="use talk.py adaptive playout")
    asyncio.run(run(parser.parse_args()))
