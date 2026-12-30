#!/usr/bin/env python3
"""Check an installed Gufo build with synthetic input and child-only diagnostics."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import tempfile
import zlib

import socket_replay as replay
from socket_tools import WEATHER


NOTE = "PRIVACY-NOTE-8472"
SYSTEM = "Answer in English. Keep replies brief. Internal label PRIVACY-SYSTEM-6201."
TOOL = "PRIVACY-SCHEMA-1193"
CALL = "PRIVACY-CALL-1758"
SENTINELS = (NOTE, "PRIVACY-SYSTEM-6201", TOOL, CALL)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def picture():
    """A synthetic 384 x 384 solid-color RGB PNG with no metadata."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">IIBBBBB", 384, 384, 8, 2, 0, 0, 0)
    pixels = (b"\x00" + b"\x7e\x2c\x84" * 384) * 384
    return replay.encode(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                         + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def cli(args, root, env):
    # Closed stdin. No recording, microphone or user output file.
    speak = [args.gufo, "speak", "--mode", "chat", "--model", args.model, "--voice", args.voice,
             "--audio", "-", "--output", root / "unused.wav", "--context", "8192"]
    dump = root / "dump"
    dump.mkdir()
    tests = []
    for key in ("OMNI_DUPLEX_TRACE_DIR", "OMNI_T2W_DUMP_DIR", "OMNI_TRACE_FILE",
                "TTS_SAVE_HIDDEN_STATES_DIR"):
        tests.append((speak, key, {key: str(dump)}))
    tests.append((speak, "TTS_SAVE_HIDDEN_STATES_DIR", {"TTS_SAVE_HIDDEN_STATES_DIR": ""}))
    tests.append((args.server, "OMNI_VISION_DUMP_DIR",
                  {"Omni_DEBUG_GRAPH": "1", "OMNI_VISION_DUMP_DIR": str(dump)}))
    for command, key, extra in tests:
        run = subprocess.run(command, cwd=root, env=env | extra, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        require(run.returncode > 0 and f"{key} for live ".encode() in run.stdout,
                f"{key} did not fail with the expected guard (exit {run.returncode})")
        require(not any(dump.iterdir()) and not (root / "unused.wav").exists(),
                f"{key} created output")
    return len(tests)


async def server(args, root, env, test, **extra):
    """Only connect to the ephemeral loopback port announced by our own child."""
    process = await asyncio.create_subprocess_exec(*args.server, cwd=root, env=env | extra,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    start_log = bytearray()
    drain = None
    try:
        async with asyncio.timeout(180):
            while line := await process.stdout.readline():
                start_log.extend(line)
                addr = re.search(rb"event=listening .*address=http://127\.0\.0\.1:(\d+)", line)
                if addr:
                    break
            else:
                raise RuntimeError(f"server exited before listening (exit {await process.wait()})")
        drain = asyncio.create_task(process.stdout.read())
        url = f"ws://127.0.0.1:{int(addr[1])}/v1/realtime"
        await test(url)
        require(process.returncode is None, f"server exited during test (exit {process.returncode})")
    finally:
        if drain is None:
            drain = asyncio.create_task(process.stdout.read())
        if process.returncode is None:
            process.terminate()
            try:
                status = await asyncio.wait_for(process.wait(), 30)
            except TimeoutError:
                process.kill()
                await process.wait()
                raise
            require(status in (0, -signal.SIGTERM), f"unexpected server shutdown {status}")
        tail = await drain
    log = bytes(start_log) + tail
    require(all(word.encode() not in log for word in (*SENTINELS, picture()[:100])),
            "synthetic input found in Gufo logs")
    return log


async def configure(ws, tools=True, reject=False):
    greeting = await replay.receive(ws)
    replay.check(greeting, type="session.created")
    replay.check(greeting["session"]["duplex"], unit_samples=replay.RATE, annotations=True)
    config = dict(instructions=SYSTEM, output_modalities=["text"])
    if tools:
        config["tools"] = [dict(WEATHER, description=TOOL)]
    await replay.send(ws, dict(type="session.update", session=config))
    event = await replay.receive(ws)
    if reject:
        replay.check(event, type="error")
        require("OMNI_FC_TRACE" in event["error"]["message"], "expected FC tracing rejection")
    else:
        replay.check(event, type="session.updated")


async def quiet(ws, args, report, count):
    await configure(ws)
    note = dict(type="input_audio_buffer.annotate", sample_start=0, listen_only=True)
    encoded = picture()
    mixed = dict(text=NOTE, image=encoded, image_id="picture", capture_ms=2**53 - 1)
    for fields in ({"image_id": "x"*65}, {"capture_ms": 2**53}, {"text": "a"*2049},
                   {"image_id": "large", "image": replay.encode(bytes((2 << 20) + 1))},
                   {"event_id": "x"*513}):
        await replay.send(ws, note | fields)
        event = await replay.receive(ws)
        replay.check(event, type="error")
        replay.check(event["error"], type="invalid_request_error")
        if "event_id" in fields:
            reflected = "event_id" in event["error"]
            report["oversized_error_id_echoed"] = reflected
            require(not (args.bounded_errors and reflected), "oversized error ID echoed")
    await replay.send(ws, dict(type="input_audio_buffer.append", audio=replay.encode(bytes(960))))
    await replay.send(ws, note | mixed | {"event_id": "discard"})
    ack = await replay.receive(ws)
    replay.check(ack, type="input_audio_buffer.annotated", text_accepted=True, sample_start=0)
    require(NOTE not in json.dumps(ack) and encoded not in json.dumps(ack), "raw staged media echoed")
    await replay.send(ws, dict(type="input_audio_buffer.clear"))
    replay.check(await replay.receive(ws), type="input_audio_buffer.cleared", sample_start=480)
    await replay.send(ws, note | mixed)
    replay.check(await replay.receive(ws), type="error")
    occupancy = []
    for index in range(count):
        pos = 480 + index * replay.RATE
        extra = {} if not index else mixed | {"image_id": f"picture-{index}", "event_id": CALL}
        await replay.send(ws, note | extra | {"sample_start": pos})
        ack = await replay.receive(ws)
        await replay.send(ws, dict(type="input_audio_buffer.append", audio=replay.encode(replay.SILENCE)))
        done = await replay.receive(ws)
        replay.check(ack, type="input_audio_buffer.annotated")
        replay.check(done, type="input_audio_buffer.processed", seq=index+1, frame_id=index+1,
                     sample_end=pos+replay.RATE, decision="listen",
                     image_status="accepted" if index else "none")
        for event in (ack, done):
            replay.check(event, sample_start=pos, listen_only=True, text_accepted=bool(index),
                         capture_ms=extra.get("capture_ms"), client_event_id=extra.get("event_id"),
                         image_id=extra.get("image_id"))
            require(NOTE not in json.dumps(event) and encoded not in json.dumps(event),
                    "raw text or image appeared in a receipt")
        occupancy.append(done["context_tokens"])
    await replay.send(ws, dict(type="input_audio_buffer.clear"))
    replay.check(await replay.receive(ws), type="input_audio_buffer.cleared",
                 sample_start=480 + count * replay.RATE)
    return sum(b < a for a, b in zip(occupancy, occupancy[1:]))


async def sockets(args, root, env, report):
    from websockets.asyncio.client import connect

    async def trace(url):
        async with connect(url, proxy=None, open_timeout=120) as ws:
            await configure(ws, reject=True)

    async def ordinary(url):
        async with connect(url, proxy=None, open_timeout=120) as ws:
            await configure(ws, tools=False)
            result = dict(units=[], calls=[])
            steps = replay.probe("probe") + [(replay.SILENCE, {"listen": True})] * 3
            await replay.stream(ws, args, "probe", steps, result,
                                replay.Responses("text", None))
            require(any(u.get("reply", {}).get("text", "").strip() for u in result["units"]),
                    "inconclusive history test, no generated text")
        async with connect(url, proxy=None, open_timeout=120) as ws:
            await quiet(ws, args, report, 3)

    async def rolling(url):
        async with connect(url, proxy=None, open_timeout=120) as ws:
            report["fc_drops"] = await quiet(ws, args, report, 24)
            require(report["fc_drops"] > 0, "FC eviction not observed")

    await server(args, root, env, trace, OMNI_FC_TRACE="")
    report["fc_trace_rejected"] = True
    log = await server(args, root, env, ordinary, OMNI_O5_WINDOW_MODE="kv_surgery",
                       OMNI_O5_CONTEXT_MAX_UNITS="2")
    lines = re.findall(rb"\[o5-window\] kv_surgery previous .*?text: ([^\r\n]*)", log)
    require(lines and not any(line.strip() for line in lines), "missing or unredacted history logs")
    report["history_checks"] = len(lines)
    report["saw_generated_span"] = bool(re.search(rb"\([1-9]\d* generations /", log))
    require(report["saw_generated_span"], "inconclusive history test, no generated span moved")
    if args.fc_window:
        log = await server(args, root, env, rolling, OMNI_O5_FC_WINDOW="1",
                           OMNI_O5_CONTEXT_MAX_TOKENS="1024", OMNI_O5_CONTEXT_LOW_TOKENS="768")
        require(b"kv_surgery DONE" in log and b"kv_surgery previous" not in log,
                "experimental FC window missing or emitting history")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gufo", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--voice", type=Path, required=True)
    parser.add_argument("--guards-only", action="store_true", help="only check rejected launches")
    parser.add_argument("--bounded-errors", action="store_true", help="require oversized error ID omission")
    parser.add_argument("--fc-window", action="store_true", help="also test experimental FC evictions")
    parser.set_defaults(fast=True, cancel=False, no_vision=False)
    args = parser.parse_args()
    args.gufo, args.model, args.voice = (p.absolute() for p in (args.gufo, args.model, args.voice))
    if args.guards_only and (args.bounded_errors or args.fc_window):
        parser.error("socket options require the full test")
    args.server = [args.gufo, "serve", "asr", "--host", "127.0.0.1", "--port", "0",
                   "--model", args.model, "--minicpmo-voice", args.voice, "--context", "8192",
                   "--minicpmo-vision"]
    with tempfile.TemporaryDirectory(prefix="minicpmo-privacy-", dir="/tmp") as work:
        env = {k: v for k, v in os.environ.items()
               if k in ("PATH", "LD_LIBRARY_PATH", "GUFO_EXTENSIONS_DIR", "XDG_RUNTIME_DIR",
                        "ROCR_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "HSA_OVERRIDE_GFX_VERSION")}
        env.update(HOME=work, TMPDIR=work)
        root = Path(work)
        report = {"rejected_launches": cli(args, root, env)}
        if not args.guards_only:
            asyncio.run(sockets(args, root, env, report))
        print(json.dumps(report))


if __name__ == "__main__":
    main()
