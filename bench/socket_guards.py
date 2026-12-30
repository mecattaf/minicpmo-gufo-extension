#!/usr/bin/env python3
"""Exercise both Gufo reader guards against a dedicated loopback MiniCPM-o server.

Run python3 bench/socket_guards.py --port 19067 with default audio output,
early text enabled and no other clients. The test deliberately closes its
own conversation. No files, microphone, speakers or external tools are used.
"""
import argparse
import asyncio
import base64
import json
import time

from socket_replay import RATE, SILENCE, check, encode, receive, send

MESSAGE = 4 << 20
APPEND = "input_audio_buffer.append"
PROCESSED = "input_audio_buffer.processed"
FULL = dict(type=APPEND, audio=encode(SILENCE))


async def stale_cancel(ws):
    """Require a correlated rejection before another reply's successful PCM."""
    previous = None
    for seq in range(1, 10):
        start = (seq - 1) * RATE
        if seq == 4:
            await send(ws, dict(type="input_audio_buffer.annotate", sample_start=start,
                                text="Count slowly from one through twenty."))
            check(await receive(ws), type="input_audio_buffer.annotated",
                  sample_start=start, text_accepted=True)
        await send(ws, FULL)
        # Ordered barrier after exactly one complete unit. No partial audio.
        await send(ws, dict(type="input_audio_buffer.clear"))
        check(await receive(ws), type=PROCESSED, seq=seq, sample_start=start, sample_end=start+RATE)
        active = request = None
        rejected = cleared = False
        samples = 0
        while not cleared or (request and not rejected):
            event = await receive(ws)
            kind = event["type"]
            if kind == "response.created":
                active = event["response"]["id"]
                if previous:
                    if active == previous:
                        raise ValueError("reused response ID")
                    request = f"stale-{seq}"
                    await send(ws, dict(type="response.cancel", event_id=request, response_id=previous))
            elif kind == "error":
                if not request or rejected:
                    raise ValueError("unexpected error during cancellation probe")
                check(event["error"], type="invalid_request_error",
                      code="response_cancel_not_active", event_id=request)
                rejected = True
            elif kind == "response.output_audio.delta" and rejected:
                check(event, response_id=active)
                pcm = base64.b64decode(event["delta"], validate=True)
                if not pcm or len(pcm) % 2:
                    raise ValueError("invalid PCM after stale cancellation")
                samples += len(pcm) // 2
            elif kind == "response.done":
                check(event["response"], id=active, status="completed")
                previous, active = active, None
            elif kind == "input_audio_buffer.cleared":
                check(event, sample_start=start + RATE)
                if active:
                    raise ValueError("clear overtook response.done")
                cleared = True
        if samples:
            return dict(seq=seq, samples_after_rejection=samples, completed_id=previous)
    raise ValueError("no stale rejection before a continuing reply's PCM. Check early text mode")


def padded_packet(key):
    # Legal JSON whitespace counts toward Gufo's queue, with only 20 ms of PCM.
    body = json.dumps(dict(type=APPEND, event_id=key, audio=encode(bytes(960))))
    return "{" + " " * (MESSAGE - len(body)) + body[1:]


async def overflow(ws, completed_id):
    """Fill exactly 8 MiB behind one in-flight native step, then send another packet."""
    packets = [padded_packet(key) for key in ("first", "second")]
    start = time.monotonic()
    await send(ws, FULL)
    for i, packet in enumerate(packets):
        await ws.send(packet)
        # A stale cancel is answered directly on the reader. Its rejection
        # proves that packet left the transport FIFO before the next write.
        key = f"reader-{i}"
        await send(ws, dict(type="response.cancel", event_id=key, response_id=completed_id))
        while True:
            event = await receive(ws)
            if event["type"] == "error":
                check(event["error"], type="invalid_request_error", code="response_cancel_not_active",
                      event_id=key)
                break
    await send(ws, dict(type=APPEND, event_id="over-limit", audio=encode(bytes(960))))
    async with asyncio.timeout(3):
        while True:
            event = await receive(ws)
            if event["type"] == "error":
                check(event["error"], type="server_error", code="duplex_input_overflow",
                      event_id="over-limit")
                break
        await ws.wait_closed()
    if ws.close_code != 1013:
        raise ValueError(f"expected worker close 1013, got {ws.close_code}")
    return dict(queued_bytes=2 * MESSAGE, close=ws.close_code,
                elapsed_ms=round(1000 * (time.monotonic() - start), 1))


async def run(port):
    from websockets.asyncio.client import connect

    host = "127.0.0.1"
    async with connect(f"ws://{host}:{port}/v1/realtime", host=host, port=port,
                       proxy=None, compression=None, open_timeout=120, close_timeout=3) as ws:
        greeting = await receive(ws)
        check(greeting, type="session.created")
        session = greeting["session"]
        check(session["duplex"], unit_samples=RATE, annotations=True)
        check(session, output_modalities=["audio"])
        async with asyncio.timeout(20):
            stale = await stale_cancel(ws)
            queue = await overflow(ws, stale["completed_id"])
        return dict(model=session["model"], stale=stale, overflow=queue)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=19067)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be in 1..65535")
    print(json.dumps(asyncio.run(run(args.port)), indent=2))
