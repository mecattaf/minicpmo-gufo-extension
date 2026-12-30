#!/usr/bin/env python3
"""Replay two fixed sentences against a dedicated loopback Gufo server.

    python3 bench/voice_replay.py --out new-directory [--port 19067] [--text]

Run once per server configuration. Clips 01/02 use sentence one at real
speed, 03/04 use sentence two unpaced. Each pair tries plain output then
the same request with one tool declared. Proposed calls are counted and
never executed or answered. Optional 05/06 are paced text controls without tools.

Keep the directory private. Each JSON records the assistant's words.
Only completed matching audio turns with signal get WAVs. A transcript
match cannot establish what was spoken or who it sounds like.

Paced timings start when the client finishes sending unit 3. First and
last text deltas give first_text_ms and reply_ms. Signal uses the FIFO
estimate. residual_ms counts PCM left after a hypothetical cut 800 ms
after onset, including later arrivals. Unpaced runs omit latency estimates.
"""
import argparse
import asyncio
import hashlib
import io
import json
from pathlib import Path
import re
from types import SimpleNamespace
import wave

import socket_replay as wire
import socket_tools


SENTENCES = ("The blue parcel is waiting by the front door.",
             "The morning train leaves at seven from platform five.")
INSTRUCTION = ("Speak in this voice. Read the supplied sentence exactly once in English, "
               "with no introduction or extra words.")


def steps(target):
    entries = [{"listen": True}, {"listen": True}, {"text": "Please repeat exactly: " + target}]
    entries.extend({} for _ in range(8))
    return [(wire.SILENCE, entry) for entry in entries]


def words(text):
    return re.findall(r"\w+", text.casefold())


def summarize(report, target, tools):
    rows = report["units"]
    if report["processed_count"] != 11:
        raise ValueError("incomplete replay")
    replies = [row["reply"] for row in rows if "reply" in row]
    text = "".join(reply["text"] for reply in replies).strip()
    deltas = [at for reply in replies for _, at in reply.get("offsets", [])]
    turns = [row["processed"] for row in rows[2:] if row["processed"]["turn_id"]]
    ended = bool(turns) and turns[-1]["turn_end"]
    complete = bool(replies) and all(reply["status"] == "completed" for reply in replies)
    matched = words(text) == words(target)
    chunks = report["chunks"]
    signal = next((c["sound_start_s"] for c in chunks if c["sound_start_s"] is not None), None)
    eligible = report["mode"] == "audio" and complete and ended and matched and signal is not None

    # Latencies start at the last microphone packet in the typed request unit.
    def lag(at):
        if report["paced"] and at is not None:
            return round(1000 * (at - rows[2]["sent_s"]), 1)

    # Hypothetical immediate FIFO cut 800 ms after signal onset. Include
    # packets arriving after the cut. No cancellation is sent.
    residual_ms = None
    if report["paced"] and signal is not None:
        cut = signal + 0.8
        remaining = 0
        for c in chunks:
            played = round((cut - c["arrival_s"] - c["queue_s"]) * wire.RATE)
            remaining += c["samples"] - min(c["samples"], max(0, played))
        residual_ms = round(1000 * remaining / wire.RATE, 2)

    return dict(words=target, text=text, matched=matched, completed=complete, ended=ended,
                tools=tools, proposed_calls=len(report["calls"]), mode=report["mode"],
                paced=report["paced"], request_unit=3, units=len(rows),
                elapsed_s=round(report["elapsed_s"], 3),
                samples=sum(c["samples"] for c in chunks), eligible=eligible,
                first_text_ms=lag(min(deltas, default=None)), reply_ms=lag(max(deltas, default=None)),
                signal_ms=lag(signal), residual_ms=residual_ms)


async def render(port, target, mode, tools, fast):
    from websockets.asyncio.client import connect

    params = dict(output_modalities=[mode], instructions=INSTRUCTION)
    if tools:
        params["tools"] = [socket_tools.WEATHER]
    args = SimpleNamespace(mode=mode, fast=fast, cancel=False, no_vision=True)
    report = dict(mode=mode, paced=not fast, calls=[], rejections={})
    buf = io.BytesIO()
    url = f"ws://127.0.0.1:{port}/v1/realtime"
    async with connect(url, host="127.0.0.1", port=port, proxy=None, open_timeout=120) as ws:
        wire.check(await wire.receive(ws), type="session.created")
        await wire.send(ws, dict(type="session.update", session=params))
        ready = await wire.receive(ws)
        wire.check(ready, type="session.updated")
        wire.check(ready["session"], output_modalities=[mode])
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, wire.RATE, 0, "NONE", "not compressed"))
            responses = wire.Responses(mode, wav if mode == "audio" else None)
            await wire.stream(ws, args, "recite", steps(target), report, responses)
    result = summarize(report, target, tools)
    return result, buf.getvalue() if result["eligible"] else None


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True, help="new private directory")
    parser.add_argument("--port", type=int, default=19067, help="dedicated Gufo port on 127.0.0.1")
    parser.add_argument("--text", action="store_true", help="also replay both sentences in text mode")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be in 1..65535")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    cases = [(s, "audio", tools, i == 1) for i, s in enumerate(SENTENCES) for tools in (False, True)]
    if args.text:
        cases.extend((s, "text", False, False) for s in SENTENCES)
    for index, case in enumerate(cases, 1):
        name = f"clip-{index:02}"
        row, wav = await render(args.port, *case)
        if wav is not None:
            (args.out / f"{name}.wav").write_bytes(wav)
            row["sha256"] = hashlib.sha256(wav).hexdigest()
        (args.out / f"{name}.json").write_text(json.dumps(row, indent=2) + "\n", encoding="utf-8")
        print(name, "match", row["matched"], "calls", row["proposed_calls"], "saved WAV", wav is not None,
              flush=True)


if __name__ == "__main__":
    asyncio.run(main())
