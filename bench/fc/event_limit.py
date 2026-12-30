#!/usr/bin/env python3
"""Verify that a queued application update gets no receipt on context_full.

Start a dedicated Gufo server with --context 4096 and OMNI_O5_FC_WINDOW=0.
Run python3 -B bench/fc/event_limit.py --url ws://127.0.0.1:19067/v1/realtime
The test uses silence and synthetic status text. No function is executed.
"""
import argparse
import asyncio
import json
import re
from urllib.parse import urlsplit

from events import consumption, queued, reject, require, update
from quiet import INSTRUCTIONS, replay, socket_tools


BODY = "red " * 255 + "blue"  # Exactly 1,024 UTF-8 bytes.


async def configure(ws, mode):
    greeting = await replay.receive(ws)
    replay.check(greeting, type="session.created")
    config = dict(instructions=INSTRUCTIONS, output_modalities=[mode], tools=[socket_tools.WEATHER])
    await replay.send(ws, dict(type="session.update", session=config))
    ack = await replay.receive(ws)
    replay.check(ack, type="session.updated")
    session = ack["session"]
    replay.check(session, output_modalities=[mode])
    replay.check(session["duplex"], annotations=True, unit_samples=replay.RATE,
                 application_events=True, tool_receipts=True)
    return session["model"]


async def attempt(ws, seq, key):
    await replay.send(ws, update(key, BODY))
    queued(await replay.receive(ws), key)
    note = replay.annotation(seq, {"listen": True})
    await replay.send(ws, note)
    fields = dict(client_event_id=note["event_id"], sample_start=note["sample_start"],
                  capture_ms=note["capture_ms"], listen_only=True, text_accepted=False)
    replay.check(await replay.receive(ws), type="input_audio_buffer.annotated", **fields)
    audio_id = f"audio-{seq}"
    await replay.send(ws, dict(type="input_audio_buffer.append", event_id=audio_id,
                               audio=replay.encode(replay.SILENCE)))
    event = await replay.receive(ws)
    if event["type"] != "error":
        consumption(event, [key])
        replay.check(event, seq=seq, frame_id=seq, sample_end=seq * replay.RATE,
                     image_status="none", decision="listen", **fields)
        require(type(event.get("context_tokens")) is int, "invalid context counter")
        return event["context_tokens"]

    error = event["error"]
    replay.check(error, type="invalid_request_error", code="invalid_request", event_id=audio_id)
    require(re.search(r"\bcontext_full\b", error["message"]), "expected explicit context_full")
    require(not any(k in json.dumps(event) for k in ("consumed_events", "consumed_results", "red red")),
            "receipt or private text in failure")
    # Ordered barrier. A late processed event or an advanced sample clock fails the test.
    await replay.send(ws, dict(type="input_audio_buffer.clear"))
    replay.check(await replay.receive(ws), type="input_audio_buffer.cleared",
                 sample_start=note["sample_start"])
    await reject(ws, update("after-error", "unpublished-sentinel"))
    return None


async def run(args):
    from websockets.asyncio.client import connect

    cells = []
    async with connect(args.url, proxy=None, open_timeout=120) as ws:
        model = await configure(ws, args.mode)
        for seq in range(1, 17):
            key = f"limit-{seq}"
            count = await attempt(ws, seq, key)
            if count is None:
                break
            require((cells[-1] if cells else 0) < count <= 4096, "unexpected context occupancy")
            cells.append(count)
        else:
            raise ValueError("no exhaustion with 16 updates, check --context and FC window")
    require(cells, "no successful unit before failure")
    # Reuse the unacknowledged ID only on a fresh socket. It must start at unit one.
    async with connect(args.url, proxy=None, open_timeout=120) as ws:
        require(await configure(ws, args.mode) == model, "model changed on reconnect")
        require(await attempt(ws, 1, key) == cells[0], "first occupancy changed on reconnect")
    return dict(model=model, mode=args.mode, body_bytes=len(BODY.encode()), queued=seq,
                consumed=len(cells), context_tokens=cells, failed_seq=seq, failure="context_full",
                clear_sample_start=len(cells) * replay.RATE, rejected_after_clear=True,
                unconsumed_id=key, reset_consumed=[key], reset_tokens=cells[0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    parser.add_argument("--mode", choices=["audio", "text"], default="text")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if not url.port or url.port == 8731 or args.url != f"ws://127.0.0.1:{url.port}/v1/realtime":
        parser.error("use a dedicated loopback Gufo test port")
    print(json.dumps(asyncio.run(run(args))))
