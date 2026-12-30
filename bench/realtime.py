#!/usr/bin/env python3
"""Exercise a running provider-driven Gufo WebSocket with a paced caller."""
import argparse
import asyncio
import base64
import hashlib
import json
import time
import wave
from pathlib import Path
from timeline import Playback
from websockets.asyncio.client import connect


async def replay(args):
    with wave.open(args.input, 'rb') as f:
        if f.getparams()[:3] != (1, 2, 24000):
            raise ValueError("Expected 24 kHz mono PCM16")
        utterance = bytes(args.lead_ms * 48) + f.readframes(f.getnframes())
        pcm = utterance + bytes(48000 * args.tail)
    playback = Playback()
    connect_start = time.monotonic()
    async with connect(args.url, open_timeout=120, proxy=None) as conn:
        async def receive():
            return json.loads(await asyncio.wait_for(conn.recv(), 120))
        event = await receive()
        if event["type"] != "session.created":
            raise ValueError(event)
        ready_ms = (time.monotonic() - connect_start) * 1000
        print("session.created", flush=True)
        for request in [{"type": "input_audio_buffer.commit"},
                        {"type": "response.create"},
                        {"type": "input_audio_buffer.append", "audio": "AA=="}]:
            await conn.send(json.dumps(request))
            result = await receive()
            if result["type"] != "error":
                raise ValueError(result)
            print(result["error"]["message"], flush=True)
        start = time.monotonic()

        send_lag = []
        async def caller():
            for offset in range(0, len(pcm), 4800):
                data = pcm[offset:offset+4800]
                await asyncio.sleep(max(0, start + (offset + len(data))/48000 - time.monotonic()))
                send_lag.append(time.monotonic() - start - (offset + len(data))/48000)
                await conn.send(json.dumps({"type": "input_audio_buffer.append",
                                            "audio": base64.b64encode(data).decode()}))

        sender = asyncio.create_task(caller())
        text = []
        completed = 0
        digest = hashlib.sha256()
        responses = []
        with wave.open(args.output, "wb") as out:
            out.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            while True:
                try:
                    event = await asyncio.wait_for(receive(), 3 if sender.done() else 1)
                except asyncio.TimeoutError:
                    if sender.done() and time.monotonic() - start > len(pcm)/48000 + 2:
                        break
                    continue
                elapsed = time.monotonic() - start
                kind = event["type"]
                if kind == "error":
                    raise RuntimeError(event)
                if kind == "response.output_audio.delta":
                    audio = base64.b64decode(event["delta"], validate=True)
                    digest.update(audio)
                    playback.append(elapsed, audio)
                    out.writeframesraw(audio)
                elif kind == "response.output_audio_transcript.delta":
                    text.append(event["delta"])
                elif kind == "response.done":
                    if event["response"]["status"] != "completed":
                        raise RuntimeError(event)
                    responses.append({"done_s": elapsed, "samples": out.getnframes(),
                                      "transcript": "".join(text)})
                    completed += 1
                    print(f"{time.monotonic()-start:.3f}s  {out.getnframes()} samples  {''.join(text)}", flush=True)
            await sender
            if not completed or not out.getnframes() or not text:
                raise RuntimeError("No complete speech response")
        if args.timeline:
            report = playback.summary(utterance)
            report.update(lead_ms=args.lead_ms, transcript="".join(text), responses=responses,
                          connect_to_ready_ms=round(ready_ms, 2),
                          max_send_lag_ms=round(1000 * max(send_lag), 2),
                          input_sha256=hashlib.sha256(utterance).hexdigest(),
                          output_sha256=digest.hexdigest())
            Path(args.timeline).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--tail", type=int, default=13)
    p.add_argument("--timeline", help="save a JSON playout estimate for one utterance")
    p.add_argument("--lead-ms", type=int, default=0, help="prepend silence before the caller")
    args = p.parse_args()
    if args.lead_ms < 0 or args.tail < 0:
        p.error("lead-ms and tail must be nonnegative")
    asyncio.run(replay(args))
