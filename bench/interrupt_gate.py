#!/usr/bin/env python3
"""Replay a synthetic spoken interruption on the actual Gufo example client."""
import argparse
from array import array
import asyncio
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import time

from socket_replay import SECOND, check, digest, receive, send
from timeline import bounds
from render import write_stereo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import talk


async def run(args):
    from websockets.asyncio.client import connect

    pcm = (args.fixtures / "count-normal" / "input.s16le").read_bytes()
    if len(pcm) != 22 * SECOND:
        raise ValueError("use the 22 second count-normal fixture")
    policy = json.loads((args.fixtures / "speech.json").read_text())["system"]
    onset, end = [8 + x for x in bounds(pcm[8*SECOND:])]
    audio = talk.Conversation(interrupt_dbfs=args.interrupt_dbfs, adaptive_buffer=args.adaptive_buffer)
    report = dict(input_sha256=digest(pcm), threshold_dbfs=args.interrupt_dbfs,
                  cue_onset_s=round(onset, 4), cue_end_s=round(end, 4), processed=0)
    transcript = StringIO()
    played = bytearray()

    async def events(ws):
        async for message in ws:
            e = json.loads(message)
            kind = e["type"]
            if kind == "input_audio_buffer.cleared":
                check(e, sample_start=len(pcm) // 2)
                return
            if kind == "input_audio_buffer.processed":
                report["processed"] += 1
                check(e, seq=report["processed"])
                if e.get("interrupt"):
                    check(e, decision="listen", listen_only=True, sample_start=report["cut_unit"])
                    report["confirmed_s"] = round(time.monotonic() - start, 4)
            yield message
        raise RuntimeError("socket closed before playback finished")

    async def caller(ws):
        worst = 0
        for pos in range(0, len(pcm), talk.FRAME):
            due = start + (pos + talk.FRAME) / SECOND
            await asyncio.sleep(max(0, due - time.monotonic()))
            worst = max(worst, time.monotonic() - due)
            mic = pcm[pos:pos+talk.FRAME]
            pending = len(audio.pending)
            outgoing, play = audio.tick(mic)
            if outgoing != mic:
                raise ValueError("microphone changed")
            note = audio.before_packet()
            if note:
                check(note, interrupt=True, listen_only=True)
                if "cut_unit" in report or not pending or any(play):
                    raise ValueError("extra cut, missed overlap or stale playback")
                report.update(cut_unit=note["sample_start"], cue_to_cut_ms=round(
                    1000*(time.monotonic()-start-onset), 1), cut_frame=pos//talk.FRAME,
                    queued_ms=round(1000*pending/SECOND, 1), before=transcript.getvalue())
                await send(ws, note)
            if audio.interrupt_at is not None and any(play):
                raise ValueError("old audio after cut")
            played.extend(play)
            await send(ws, dict(type="input_audio_buffer.append",
                                audio=base64.b64encode(outgoing).decode()))
        report["max_send_lag_ms"] = round(1000*worst, 2)
        await send(ws, {"type": "input_audio_buffer.clear"})

    async with connect(args.url, open_timeout=120, proxy=None) as ws:
        greeting = await receive(ws)
        check(greeting, type="session.created")
        session = greeting["session"]
        check(session["duplex"], annotations=True, interrupt=True, unit_samples=talk.RATE)
        report["model"] = session["model"]
        await send(ws, dict(type="session.update", session={"instructions": policy}))
        check(await receive(ws), type="session.updated")
        start = time.monotonic()
        with redirect_stdout(transcript):
            async with asyncio.TaskGroup() as group:
                group.create_task(talk.receive(events(ws), audio))
                group.create_task(caller(ws))

    if report["processed"] != 22 or "confirmed_s" not in report or audio.interrupt_at is not None:
        raise ValueError("incomplete exchange or no confirmed cut")
    # End the fixture after the last receipt, preserving queued playback
    # without supplying any further microphone input to the model.
    report["drained_samples"] = len(audio.pending) // 2
    while audio.pending:
        _, play = audio.tick(talk.SILENCE)
        played.extend(play)
    cut = report["cut_frame"] * talk.FRAME
    old = bounds(played[:cut])
    new = bounds(played[cut:])
    if not old or not new or not 8 <= cut/SECOND <= 11:
        raise ValueError("no correction during active output")
    # tick() reads a whole microphone block before writing to the speaker.
    # Place the first speaker frame at 20 ms on the shared sample clock.
    offset = talk.FRAME / SECOND
    report.update(playout_offset_ms=round(offset*1000), adaptive_buffer=args.adaptive_buffer,
                  remaining_samples=len(audio.pending)//2,
                  last_old_ms=round(1000*(offset+old[1]-onset), 1),
                  next_signal_ms=round(1000*(offset+cut/SECOND+new[0]-end), 1),
                  after=transcript.getvalue()[len(report["before"]):],
                  output_sha256=digest(played))
    if args.stereo:
        write_stereo(args.stereo, array("h", pcm), array("h", talk.SILENCE+played))
        report["stereo_sha256"] = digest(args.stereo.read_bytes())
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--interrupt-dbfs", type=float, default=-35)
    parser.add_argument("--adaptive-buffer", action="store_true")
    parser.add_argument("--stereo", type=Path, help="save a timed stereo WAV from this synthetic replay")
    asyncio.run(asyncio.wait_for(run(parser.parse_args()), 150))
