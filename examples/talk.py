#!/usr/bin/env python3
"""PipeWire client for a Gufo continuous voice socket. Use headphones."""
import argparse
import asyncio
import base64
import json
import sys
from contextlib import AsyncExitStack

RATE = 24000
FRAME = RATE * 2 // 50  # 20 ms mono PCM16
SILENCE = bytes(FRAME)


class Audio:
    def __init__(self, buffer_ms=0):
        self.paused = self.muted = False
        self.pending = bytearray()
        self.buffer_bytes = buffer_ms * RATE // 1000 * 2

    def append(self, pcm):
        if len(pcm) % 2:
            raise ValueError("partial PCM16 sample")
        if not self.pending and pcm:
            self.pending.extend(bytes(self.buffer_bytes))
        self.pending.extend(pcm)
        if len(self.pending) > 5 * RATE * 2:
            raise RuntimeError("more than five seconds of playback queued")

    def tick(self, mic):
        if self.paused:
            return None, SILENCE
        output = bytes(self.pending[:FRAME]).ljust(FRAME, b"\0")
        del self.pending[:FRAME]
        return SILENCE if self.muted else mic, output


async def pump(ws, audio, mic, speaker):
    while True:
        mic_frame = await mic.readexactly(FRAME)
        send, play = audio.tick(mic_frame)
        speaker.write(play)
        await speaker.drain()
        if send is not None:
            await ws.send(json.dumps(dict(type="input_audio_buffer.append",
                                          audio=base64.b64encode(send).decode())))


async def receive(ws, audio):
    async for message in ws:
        event = json.loads(message)
        if event["type"] == "error":
            raise RuntimeError(event["error"])
        if event["type"] == "response.output_audio.delta":
            audio.append(base64.b64decode(event["delta"], validate=True))
        if event["type"] == "response.output_audio_transcript.delta":
            print(event["delta"], end="", flush=True)


async def controls(audio):
    stream = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    pipe, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(stream), sys.stdin)
    try:
        print("Enter pauses/resumes, m + Enter mutes/unmutes, q + Enter quits.", flush=True)
        while line := await stream.readline():
            key = line.strip().lower()
            if key == b"q":
                return
            if key == b"":
                audio.paused = not audio.paused
            elif key == b"m":
                audio.muted = not audio.muted
            else:
                print("Use Enter, m or q.", flush=True)
                continue
            status = "paused" if audio.paused else "running"
            print(f"\n[{status}, mic {'muted' if audio.muted else 'on'}]", flush=True)
    finally:
        pipe.close()


async def close(child):
    if child.returncode is None:
        child.terminate()
    await child.wait()


async def run(args):
    from websockets.asyncio.client import connect
    async with connect(args.url, open_timeout=120, proxy=None) as ws, AsyncExitStack() as stack:
        event = json.loads(await asyncio.wait_for(ws.recv(), 120))
        if event["type"] != "session.created":
            raise RuntimeError(event)
        audio = Audio(args.buffer_ms)
        fmt = ["--raw", "--format", "s16", "--rate", str(RATE), "--channels", "1",
               "--latency", "20ms", "-"]
        speaker = await asyncio.create_subprocess_exec("pw-play", *fmt, stdin=asyncio.subprocess.PIPE)
        stack.push_async_callback(close, speaker)
        mic = await asyncio.create_subprocess_exec("pw-record", *fmt, stdout=asyncio.subprocess.PIPE)
        stack.push_async_callback(close, mic)
        tasks = [asyncio.create_task(coro) for coro in (
            pump(ws, audio, mic.stdout, speaker.stdin), receive(ws, audio), controls(audio))]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    p.add_argument("--buffer-ms", type=int, default=0, help="prefill on an empty playback queue (0 to 500)")
    args = p.parse_args()
    if not 0 <= args.buffer_ms <= 500:
        p.error("--buffer-ms must be 0 to 500")
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass
