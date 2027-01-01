#!/usr/bin/env python3
"""Replay the terminal client's local pause against a live socket, without devices."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import sys
import time
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from talk import Conversation, FRAME, SILENCE, pump, receive
from websockets.asyncio.client import connect


class Caller:
    def __init__(self, audio, pcm, hold, start):
        self.audio = audio
        self.pcm = pcm
        self.hold = hold
        self.start = start
        self.index = 0

    async def readexactly(self, count):
        assert count == FRAME
        await asyncio.sleep(self.start + (self.index+1)/50 - time.monotonic())
        i = self.index
        self.index += 1
        self.audio.paused = 400 <= i < 400 + self.hold
        if self.audio.paused:
            return bytes([99]) * FRAME  # must never reach the model
        pos = (i if i < 400 else i-self.hold) * FRAME
        return self.pcm[pos:pos+count].ljust(FRAME, b"\0")


class Speaker:
    def __init__(self):
        self.pcm = bytearray()

    def write(self, data):
        self.pcm.extend(data)

    async def drain(self):
        pass


class Capture(Conversation):
    def __init__(self, lead):
        super().__init__(lead)
        self.reply = bytearray()
        self.caller = bytearray()

    def append(self, pcm):
        self.reply.extend(pcm)
        super().append(pcm)

    def tick(self, mic):
        send, play = super().tick(mic)
        if send is not None:
            self.caller.extend(send)
        return send, play


async def run(args):
    with wave.open(args.input, "rb") as wav:
        if wav.getparams()[:3] != (1, 2, 24000):
            raise ValueError("use caller24.wav")
        pcm = wav.readframes(wav.getnframes())
    async with connect(args.url, proxy=None, open_timeout=120) as ws:
        if json.loads(await ws.recv())["type"] != "session.created":
            raise ValueError("missing session")
        audio = Capture(args.buffer_ms)
        hold = 150
        speaker = Speaker()
        start = time.monotonic()
        caller = Caller(audio, pcm, hold, start)
        read = asyncio.create_task(receive(ws, audio))
        send = asyncio.create_task(pump(ws, audio, caller, speaker))
        try:
            done, _ = await asyncio.wait([send, read], timeout=23, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
                raise RuntimeError("session ended early")
        finally:
            send.cancel()
            read.cancel()
            await asyncio.gather(send, read, return_exceptions=True)
    lo, hi = 400 * FRAME, (400 + hold) * FRAME
    if (audio.caller != pcm.ljust(len(audio.caller), b"\0") or not audio.reply or
            audio.pending or speaker.pcm[lo:hi] != SILENCE * hold or
            not any(speaker.pcm[lo-5*FRAME:lo]) or not any(speaker.pcm[hi:hi+5*FRAME])):
        raise AssertionError("pause or resumption not observed during speech")
    # Match the entire response as a contiguous waveform after undoing the
    # three-second hold. Sufficient prebuffer is needed to avoid underruns.
    joined = speaker.pcm[:lo] + speaker.pcm[hi:]
    pos = joined.find(audio.reply)
    if pos < 0 or any(joined[:pos]) or any(joined[pos+len(audio.reply):]):
        raise AssertionError("underrun, lost or duplicated samples")
    with wave.open(args.output, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        wav.writeframes(speaker.pcm)
    print("\n", json.dumps(dict(output_sha256=hashlib.sha256(audio.reply).hexdigest(),
                                reply_samples=len(audio.reply)//2, held_samples=(hi-lo)//2,
                                start_sample=pos//2, buffer_ms=args.buffer_ms)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--buffer-ms", type=int, default=200)
    asyncio.run(run(p.parse_args()))
