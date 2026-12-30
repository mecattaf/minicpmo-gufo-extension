#!/usr/bin/env python3
"""Prove per-picture resolution changes on one paced Gufo connection."""
import argparse
import asyncio
import json
import re
from pathlib import Path
import wave

from receipts import record
import socket_replay as socket


def layout(root):
    # The first four frames use identical bytes. Reuse is valid on frame 3
    # only. A missing frame is observed at 6, after the tight crop.
    frames = [(1, "screen", None), (2, "screen", 6), (3, "screen", 6),
              (4, "screen", None), (5, "crop", 1), (6, None, None),
              (20, "screen", 1), (21, "changed", 6), (22, "changed", None)]
    question = list(socket.fixture(root, "screen"))
    steps = [(socket.SILENCE, {}) for _ in range(38)]
    for start in (6, 22):
        for i, (pcm, _) in enumerate(question[3:]):
            steps[start+i] = pcm, {}
    for seq in [*range(1, 7), *range(20, 23)]:
        steps[seq-1][1]["listen"] = True
    for seq, key, slices in frames:
        unit = steps[seq-1][1]
        unit["image_seq"] = seq
        if key:
            unit["image"] = (root/"assets"/f"{key}.png").read_bytes()
        if slices:
            unit["slices"] = slices
    return steps


async def reject(ws, report, image):
    normal = dict(type="input_audio_buffer.annotate", sample_start=0,
                  image_id="screen", image=socket.encode(image))
    requests = {key: dict(normal, image_max_slices=v) for key, v in
                [("zero", 0), ("negative", -1), ("excess", 7), ("huge", 10),
                 ("fraction", 1.5), ("boolean", True), ("string", "6")]}
    requests["absent"] = dict(type=normal["type"], sample_start=0, image_id="missing", image_max_slices=6)
    requests["ordinary"] = dict(type="input_audio_buffer.event", text="Independent update")
    for key, msg in requests.items():
        await socket.send(ws, dict(msg, event_id=key))
        event = await socket.receive(ws)
        socket.check(event, type="error")
        socket.check(event["error"], type="invalid_request_error", event_id=key)
        report["rejections"][key] = event["error"]["code"]


def validate(data, steps):
    if data["calls"]:
        raise ValueError("unexpected tool call")
    for row, (_, entry) in zip(data["units"], steps, strict=True):
        expected = entry.get("slices", 1) if "image" in entry else 0
        socket.check(row["processed"], image_max_slices=expected,
                     consumed_events=[], consumed_results=[])
    if bool(data["chunks"]) != (data["mode"] == "audio"):
        raise ValueError("wrong audio output")


async def run(args):
    from websockets.asyncio.client import connect

    steps = layout(args.fixtures)
    settings = dict(output_modalities=[args.mode],
                    instructions=json.loads((args.fixtures/"speech.json").read_text())["system"])
    report = dict(case="inspection", mode=args.mode, paced=not args.fast, provider=args.label,
                  rejections={}, calls=[], input_sha256=socket.digest(b"".join(p for p, _ in steps)),
                  session_update_sha256=socket.digest(json.dumps(settings).encode()))
    args.out.mkdir(parents=True, exist_ok=False)
    path = args.out / "inspection.json"
    try:
        async with connect(f"ws://127.0.0.1:{args.port}/v1/realtime", open_timeout=120, proxy=None) as ws:
            greeting = await socket.receive(ws)
            socket.check(greeting, type="session.created")
            report.update(model=greeting["session"]["model"], duplex=greeting["session"]["duplex"])
            await socket.send(ws, dict(type="session.update", session=settings))
            ready = await socket.receive(ws)
            socket.check(ready, type="session.updated")
            for caps in (report["duplex"], ready["session"]["duplex"]):
                socket.check(caps, annotations=True, image_default_slices=1, image_max_slices=6,
                             vision=True, application_events=False, tool_receipts=False, interrupt=True)
            await reject(ws, report, steps[0][1]["image"])
            with wave.open(str(path.with_suffix(".wav")), "wb") as wav:
                wav.setparams((1, 2, socket.RATE, 0, "NONE", "not compressed"))
                await socket.stream(ws, args, "inspection", steps, report, socket.Responses(args.mode, wav))
            validate(report, steps)
            report["completed"] = True
    finally:
        path.write_text(json.dumps(report, ensure_ascii=False))
    result = record(path)
    result["applied"] = [[r["seq"], r["processed"]["image_max_slices"]]
                         for r in report["units"] if "image_seq" in r]
    result["duplex"] = report["duplex"]
    result["questions"] = []
    for start, end, expected in ((7, 19, "7284"), (23, 38, "5932")):
        caller_end = max(r.get("caller_end_s", 0) for r in report["units"][start-1:end])
        signal = next((c["sound_start_s"] for c in report["chunks"]
                       if start <= c["seq"] <= end and c["sound_start_s"] is not None), None)
        text = "".join(t for seq, t in result["text"] if start <= seq <= end)
        # Time the delta completing the expected digits. Check the final
        # transcript for corrections or negation before treating it as correct.
        prefix = ""
        matched = None
        for row in report["units"][start-1:end]:
            reply = row.get("reply", {})
            for offset, at in reply.get("offsets", []):
                digits = re.sub(r"\D", "", prefix + reply["text"][:offset])
                if expected in digits and matched is None:
                    matched = at
            prefix += reply.get("text", "")
        result["questions"].append(dict(expected=expected, text=text,
             digits_ms=round(1000*(matched-caller_end), 1) if matched is not None and not args.fast else None,
             gap_ms=round(1000*(signal-caller_end), 1) if signal is not None and not args.fast else None))
    print(json.dumps(result, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=19067)
    p.add_argument("--label", required=True)
    p.add_argument("--fixtures", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mode", choices=("audio", "text"), default="audio")
    p.add_argument("--fast", action="store_true")
    p.set_defaults(cancel=False, no_vision=False)
    args = p.parse_args()
    if args.port == 8731 or not 1 <= args.port <= 65535:
        p.error("use a dedicated test port")
    asyncio.run(run(args))
