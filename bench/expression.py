#!/usr/bin/env python3
"""Synthetic delivery requests for Gufo. Prompt examples are test inputs only."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import wave

import socket_replay as wire

SYSTEM = ("Speak in this voice. Read the supplied sentence exactly once in English, "
          "with no introduction or extra words. Do not speak the directions.")
LINES = ("We can take the train, and meet them at the station.",
         "The blue parcel is waiting by the front door.")
REQUESTS = {
    "plain": "",
    "repeat": "",
    "slow": "Speak very slowly and clearly.",
    "fast": "Speak very quickly, as if in a hurry.",
    "lift": "Sound delighted and enthusiastic. Let your voice rise at the end.",
    "quiet": "Sound sad and subdued. Let your voice fall at the end.",
    "accent": "Strongly emphasize the first word. Pause for one second after the fourth word.",
}
WIDTH = 12


def plan(line, conditions, local):
    frames = []
    for condition in conditions:
        sentence = "Please repeat exactly: " + line
        if local and REQUESTS[condition]:
            sentence = REQUESTS[condition] + " " + sentence
        for seq in range(1, WIDTH + 1):
            annotation = {"text": sentence} if seq == 3 else {"listen": True} if seq < 3 else {}
            frames.append((wire.SILENCE, annotation))
    return frames


async def run(args, index, line, conditions, local, mode="audio"):
    from websockets.asyncio.client import connect

    tag = "turn" if local else conditions[0]
    target = args.out / f"{index}-{tag}-{mode}"
    steps = plan(line, conditions, local)
    style = "" if local else REQUESTS[conditions[0]]
    instructions = (SYSTEM + " " + style).rstrip()
    report = dict(case="delivery", mode=mode, paced=False, rejections={}, calls=[],
                  conditions=conditions, local=local, instructions=instructions, line=line)
    async with connect(f"ws://127.0.0.1:{args.port}/v1/realtime", open_timeout=120, proxy=None) as ws:
        greeting = await wire.receive(ws)
        wire.check(greeting, type="session.created")
        report["model"] = greeting["session"]["model"]
        await wire.send(ws, dict(type="session.update",
                        session=dict(output_modalities=[mode], instructions=instructions)))
        wire.check(await wire.receive(ws), type="session.updated")
        config = SimpleNamespace(mode=mode, fast=True, no_vision=True, cancel=False)
        with wave.open(str(target.with_suffix(".wav")), "wb") as wav:
            wav.setparams((1, 2, wire.RATE, 0, "NONE", "not compressed"))
            await wire.stream(ws, config, "delivery", steps, report, wire.Responses(mode, wav))
    if report["calls"] or report["processed_count"] != len(steps):
        raise ValueError("unexpected tool or missing unit")
    if mode == "text" and report["chunks"]:
        raise ValueError("PCM on text socket")
    with wave.open(str(target.with_suffix(".wav")), "rb") as wav:
        pcm = wav.readframes(wav.getnframes())
    if len(pcm) != 2 * sum(c["samples"] for c in report["chunks"]):
        raise ValueError("incomplete PCM")
    report["blocks"] = []
    cursor = 0
    for i, cond in enumerate(conditions):
        rows = report["units"][i*WIDTH:(i+1)*WIDTH]
        replies = [u["reply"] for u in rows if "reply" in u]
        if any(r["status"] != "completed" for r in replies):
            raise ValueError("incomplete response")
        raw = "".join(r["text"] for r in replies)
        spoken = [u["processed"] for u in rows if u["processed"]["decision"] == "speak"]
        count = sum(r["samples"] for r in replies)
        block = dict(condition=cond, text=raw, exact=raw.strip() == line,
                     turns=sorted({m["turn_id"] for m in spoken}),
                     ends=[u["seq"] for u in rows if u["processed"]["turn_end"]],
                     start=cursor, samples=count,
                     pcm_sha256=hashlib.sha256(pcm[2*cursor:2*(cursor+count)]).hexdigest())
        report["blocks"].append(block)
        cursor += count
        print(target.name, cond, block["exact"], block["turns"], block["ends"], count, raw, flush=True)
    if 2*cursor != len(pcm):
        raise ValueError("unaccounted PCM")
    target.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False))


async def matrix(args):
    args.out.mkdir(parents=True, exist_ok=False)
    for i, line in enumerate(LINES, 1):
        for cond in REQUESTS:
            await run(args, i, line, [cond], False)
        middle = list(REQUESTS)[2:]
        if i == 2:
            middle.reverse()
        await run(args, i, line, ["plain", *middle, "repeat"], True)
        await run(args, i, line, ["plain", "accent", "repeat"], True, "text")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--port", type=int, default=19067)
    args = parser.parse_args()
    if args.port == 8731 or not 1 <= args.port <= 65535:
        parser.error("use a dedicated loopback Gufo test port")
    asyncio.run(matrix(args))
