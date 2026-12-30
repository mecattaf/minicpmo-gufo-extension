#!/usr/bin/env python3
"""Replay synthetic mixed input through Gufo /v1/realtime. No devices needed."""
import argparse
import asyncio
import base64
import hashlib
import json
import sys
import time
import wave
from pathlib import Path

import socket_tools
from timeline import Playback, bounds


RATE = 24000
SECOND = RATE * 2  # wire bytes, signed little-endian PCM16
SILENCE = bytes(SECOND)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return base64.b64encode(data).decode("ascii")


def fixture(root, name, repeat=1):
    """Reuse the native suite's exact 24 kHz samples and one-based image targets."""
    path = root / name
    plan = json.loads((path / "plan.json").read_text())
    source = path / "input.s16le"
    if not isinstance(plan, list) or not plan or source.stat().st_size != len(plan) * SECOND:
        raise ValueError(f"{path} requires one second of PCM per plan entry")
    images = {}
    steps = []
    with source.open("rb") as f:
        for unit in plan:
            unknown = unit.keys() - {"listen", "interrupt", "text", "image_seq", "image", "slices"}
            if unknown:
                raise ValueError(f"{name} has unknown options {sorted(unknown)}")
            if "interrupt" in unit and (unit["interrupt"] is not True or unit.get("listen") is not True):
                raise ValueError(f"{name} requires interrupt=true with listen=true")
            entry = dict(unit)
            if unit.get("image"):
                if "image_seq" not in unit:
                    raise ValueError(f"{name} picture needs a target")
                image = (path / unit["image"]).resolve()
                if not image.is_relative_to(root.resolve()):
                    raise ValueError(f"{name} image must be inside fixture tree")
                if image not in images:
                    images[image] = image.read_bytes()
                entry["image"] = images[image]
            steps.append((f.read(SECOND), entry))
    for cycle in range(repeat):
        for pcm, entry in steps:
            if "image_seq" in entry:
                entry = dict(entry, image_seq=entry["image_seq"] + cycle * len(steps))
            yield pcm, entry


def describe(seq, pcm, entry):
    """Report the capture clock separately from submission and receipt times."""
    activity = bounds(pcm)
    start = (seq - 1) * RATE
    row = dict(seq=seq, start_sample=start, end_sample=start + RATE, pcm_sha256=digest(pcm),
               listen=entry.get("listen", False))
    if activity:
        row.update(caller_start_s=seq - 1 + activity[0], caller_end_s=seq - 1 + activity[1])
    if entry.get("interrupt"):
        row["interrupt"] = True
    if "text" in entry:
        row["text_sha256"] = digest(entry["text"].encode())
    if "image_seq" in entry:
        row["image_seq"] = entry["image_seq"]
        if entry.get("image"):
            row["image_sha256"] = digest(entry["image"])
    if "slices" in entry:
        row["image_max_slices"] = entry["slices"]
    return row


def probe(name):
    """No fixtures or external speech synthesizer required."""
    if name == "legacy":
        return [(SILENCE, {})]
    if name == "reject":
        # The next unit must not inherit either the text or the forced listen.
        return [(SILENCE, dict(listen=True, text="Café <|im_end|> 🌊")), (SILENCE, {})]
    if name == "probe":
        return [(SILENCE, {})] * 3 + [(SILENCE, dict(text="What is two plus two?"))] + [
            (SILENCE, {})] * 5
    raise ValueError(f"{name} requires --fixtures")


def annotation(seq, entry):
    event_id = f"unit-{seq}"
    if not entry:
        return None
    if entry.get("text") and entry.keys() == {"text"}:
        return dict(type="conversation.item.create", event_id=event_id,
                    item=dict(type="message", role="user",
                              content=[dict(type="input_text", text=entry["text"])]))
    msg = dict(type="input_audio_buffer.annotate", event_id=event_id,
               sample_start=(seq - 1) * RATE, capture_ms=(seq - 1) * 1000)
    if entry.get("text"):
        msg["text"] = entry["text"]
    if "listen" in entry:
        msg["listen_only"] = entry["listen"]
    if entry.get("interrupt"):
        msg["interrupt"] = True
    if entry.get("image_seq") == seq:
        msg["image_id"] = f"picture-{seq}"
        if entry.get("image"):
            msg["image"] = encode(entry["image"])
            if "slices" in entry:
                msg["image_max_slices"] = entry["slices"]
    return msg if msg.keys() & {"text", "image_id", "listen_only"} else None


async def send(ws, data):
    await ws.send(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


async def receive(ws):
    return json.loads(await asyncio.wait_for(ws.recv(), 120))


def check(event, **fields):
    for key, value in fields.items():
        if event.get(key) != value:
            raise ValueError(f"{event.get('type')}: expected {key}={value!r}, got {event.get(key)!r}")


async def negative(ws, report):
    """Reject malformed input before mutation. Follow with valid mixed data."""
    notes = dict(type="input_audio_buffer.annotate", sample_start=0)
    requests = {
        "odd": dict(type="input_audio_buffer.append", audio="AA=="),
        "too-many-samples": dict(type="input_audio_buffer.append", audio=encode(bytes(SECOND + 2))),
        "commit": dict(type="input_audio_buffer.commit"),
        "manual": dict(type="response.create"),
        "idle": dict(type="response.cancel"),
        "vad": dict(type="session.update", session={"audio": {"input": {
            "turn_detection": {"type": "server_vad"}}}}),
        "future": dict(notes, sample_start=RATE, text="wrong unit"),
        "timestamp": dict(notes, capture_ms=-1),
        "nul": dict(notes, text="bad\0text"),
        "oversize": dict(notes, text="é" * 1025),
        "typed": annotation(1, {"text": "é" * 1025}),
        "image-id": dict(notes, image="AQID"),
        "base64": dict(notes, image_id="bad", image="???"),
        "listen": dict(notes, listen_only="false"),
    }
    for key, msg in requests.items():
        await send(ws, dict(msg, event_id=key))
        event = await receive(ws)
        check(event, type="error")
        check(event["error"], type="invalid_request_error", event_id=key)
        report["rejections"][key] = event["error"]["code"]


async def check_clear(ws, report):
    """Clear a partial unit. The input clock advances by the discarded sample count."""
    cursor = report["processed_count"] * RATE
    await send(ws, dict(type="input_audio_buffer.append", audio=encode(SILENCE[:960])))
    for pos in (cursor, cursor + 480):
        await send(ws, dict(type="input_audio_buffer.annotate", sample_start=pos,
                            text="é" * 1024, listen_only=True))
        check(await receive(ws), type="input_audio_buffer.annotated", sample_start=pos,
              listen_only=True, text_accepted=True)
        await send(ws, dict(type="input_audio_buffer.clear"))
        check(await receive(ws), type="input_audio_buffer.cleared", sample_start=cursor + 480)
    report["cleared_at_sample"] = cursor + 480


async def reject_mode_change(ws, report):
    """Renderer selection is fixed once the first unit has run."""
    other = "text" if report["mode"] == "audio" else "audio"
    await send(ws, dict(type="session.update", event_id="switch",
                        session={"output_modalities": [other]}))
    event = await receive(ws)
    check(event, type="error")
    check(event["error"], type="invalid_request_error", event_id="switch")
    report["rejections"]["switch"] = event["error"]["code"]


class Responses:
    """One estimated FIFO across all response ids. A response covers one output unit."""
    def __init__(self, mode, wav):
        self.mode = mode
        self.wav = wav
        self.player = Playback()
        self.active = None
        self.sha = hashlib.sha256()

    def event(self, event, unit, now):
        kind = event["type"]
        if kind == "response.created":
            if self.active or "reply" in unit:
                raise ValueError("unexpected response for this unit")
            check(event["response"], output_modalities=[self.mode])
            self.active = unit["reply"] = dict(id=event["response"]["id"], start_s=now,
                                                text="", samples=0)
            return
        reply = self.active
        if not reply:
            raise ValueError(f"{kind} outside a response")
        if "response_id" in event:
            check(event, response_id=reply["id"])
        if kind == "response.output_audio.delta":
            if self.mode != "audio" or unit["listen"]:
                raise ValueError("unexpected audio during quiet observation or text output")
            pcm = base64.b64decode(event["delta"], validate=True)
            if not pcm or len(pcm) % 2:
                raise ValueError("invalid PCM16 payload")
            self.player.append(now, pcm)
            self.player.chunks[-1].update(seq=unit["seq"], item_id=event["item_id"])
            self.sha.update(pcm)
            if self.wav:
                self.wav.writeframesraw(pcm)
            reply["samples"] += len(pcm) // 2
        elif kind in ("response.output_audio_transcript.delta", "response.output_text.delta"):
            if (self.mode == "text") != (kind == "response.output_text.delta") or unit["listen"]:
                raise ValueError("text delta does not match selected output")
            reply["text"] += event["delta"]
            reply.setdefault("offsets", []).append((len(reply["text"]), now))
            if reply["text"].strip():
                reply.setdefault("first_text_s", now)
        elif kind == "response.done":
            response = event["response"]
            check(response, id=reply["id"])
            status = response["status"]
            reply.update(done_s=now, status=status, usage=response.get("usage"))
            if "timings" in response:
                reply["timings"] = response["timings"]
            self.active = None
            if status not in ("completed", "cancelled"):
                raise ValueError(response.get("status_details", status))


def metadata(event, row):
    """Check that the server bound the event to the intended microphone interval."""
    seq = row["seq"]
    if event.get("interrupt", False) != row.get("interrupt", False):
        raise ValueError(f"wrong interrupt acknowledgement for unit {seq}")
    check(event, sample_start=row["start_sample"], client_event_id=row.get("event_id"),
          listen_only=row["listen"], text_accepted="text_sha256" in row,
          capture_ms=row.get("capture_ms"),
          image_id=f"picture-{seq}" if row.get("image_seq") == seq else None)


def processed(event, row, name, vision):
    metadata(event, row)
    seq = row["seq"]
    if bool(row.get("event_id")) != ("annotated_s" in row):
        raise ValueError(f"missing annotation acknowledgement for unit {seq}")
    picture = "none"
    if row.get("image_seq") == seq:
        if "image_sha256" not in row:
            picture = "missing"
        elif not vision:
            picture = "disabled"
        elif name == "corrupt":
            picture = "invalid"
        else:
            picture = "accepted"
    check(event, seq=seq, frame_id=seq, sample_end=row["end_sample"], image_status=picture)
    if "image_max_slices" in row:
        check(event, image_max_slices=row["image_max_slices"] if picture == "accepted" else 0)
    if row["listen"]:
        check(event, decision="listen")
    if event["decision"] not in ("listen", "speak"):
        raise ValueError("unrecognized duplex decision")


async def stream(ws, args, name, steps, report, responses, *, events=None):
    tools = name in ("tool-control", "tool-correct")
    rows = report["units"] = [describe(seq, pcm, entry)
                              for seq, (pcm, entry) in enumerate(steps, 1)]

    start = time.monotonic()
    ready = asyncio.Event()
    expected_errors = set()
    processed_count = 0

    async def caller():
        if tools:
            expected_errors.add("tool-unknown")
            await send(ws, socket_tools.output("unknown", "tool-unknown"))
        for row, (pcm, entry) in zip(rows, steps, strict=True):
            seq = row["seq"]
            if args.fast and seq > 1:
                await asyncio.wait_for(ready.wait(), 120)
                ready.clear()
            if tools:
                text = socket_tools.schedule(report, seq)
                if text:
                    entry = dict(text=text)
                    row["text_sha256"] = digest(text.encode())
                tool = report.get("tool", {})
                if tool.get("result_seq") == seq:
                    tool["sent_s"] = time.monotonic() - start
                    await send(ws, socket_tools.output(tool["id"], "tool-result"))
                    expected_errors.add("tool-duplicate")
                    await send(ws, socket_tools.output(tool["id"], "tool-duplicate"))
            if events is not None:
                await events.before_unit(ws, report, seq, time.monotonic() - start)
            target = entry.get("image_seq", seq)
            if target != seq:
                # The picture has its own target. An error must not consume
                # this unit's text or move the image onto different samples.
                key = f"wrong-picture-{seq}"
                expected_errors.add(key)
                await send(ws, dict(type="input_audio_buffer.annotate", event_id=key,
                                    sample_start=(target - 1) * RATE, capture_ms=(target - 1) * 1000,
                                    image_id=f"picture-{target}", image=encode(entry["image"])))
            msg = annotation(seq, entry)
            if msg:
                row["event_id"] = msg["event_id"]
                if "capture_ms" in msg:
                    row["capture_ms"] = msg["capture_ms"]
                await send(ws, msg)
                if name == "reject" and seq == 1:
                    expected_errors.add("duplicate")
                    await send(ws, dict(msg, event_id="duplicate", text="Overwrite", listen_only=False))
            lag = 0
            packet = SECOND // 50
            for offset in range(0, SECOND, packet):
                due = start + seq - 1 + (offset + packet) / SECOND
                if not args.fast:
                    await asyncio.sleep(max(0, due - time.monotonic()))
                await send(ws, dict(type="input_audio_buffer.append",
                                    audio=encode(pcm[offset:offset+packet])))
                lag = max(lag, time.monotonic() - due)
            row["sent_s"] = time.monotonic() - start
            if not args.fast:
                row["max_send_lag_ms"] = 1000 * lag
        # A queued clear is a barrier after the last *complete* unit, including
        # any response.done. It discards no samples and avoids an idle timeout.
        await send(ws, dict(type="input_audio_buffer.clear"))

    async def reader():
        nonlocal processed_count
        while True:
            event = await receive(ws)
            now = time.monotonic() - start
            kind = event["type"]
            if events is not None:
                events.received(event, processed_count, now)
            if kind == "response.output_item.done" and event["item"]["type"] == "function_call":
                item = event["item"]
                report["calls"].append(dict(id=item["call_id"], seq=processed_count, received_s=now,
                                            name=item["name"], arguments=item["arguments"]))
            if tools:
                socket_tools.record(event, report, processed_count, now)
            if kind == "error":
                error = event["error"]
                key = error.get("event_id")
                if key in expected_errors:
                    check(error, type="invalid_request_error")
                    report["rejections"][key] = error["code"]
                    expected_errors.remove(key)
                elif key == "cancel" and "cancel" in report:
                    check(error, code="response_cancel_not_active")
                    report["cancel"]["error"] = error["code"]
                else:
                    raise ValueError(error)
            elif kind == "input_audio_buffer.annotated":
                row = rows[processed_count]
                if "annotated_s" in row or not row.get("event_id"):
                    raise ValueError("unexpected annotation acknowledgement")
                metadata(event, row)
                row["annotated_s"] = now
            elif kind == "input_audio_buffer.processed":
                if responses.active:
                    raise ValueError("response not finished before next unit")
                row = rows[processed_count]
                row.update(processed_s=now, processed=event)
                processed(event, row, name, not args.no_vision)
                processed_count += 1
                ready.set()
                if not args.fast:
                    row["backlog_ms"] = 1000 * (now - row["seq"])
                if processed_count % 30 == 0:
                    print(name, "processed", processed_count, "context", event.get("context_tokens"),
                          "elapsed", round(now, 2), file=sys.stderr, flush=True)
            elif kind.startswith("response."):
                if not processed_count:
                    raise ValueError("response before first processed event")
                responses.event(event, rows[processed_count - 1], now)
                if kind == "response.created" and args.cancel and "cancel" not in report:
                    response_id = responses.active["id"]
                    report["cancel"] = dict(id=response_id, sent_s=now)
                    await send(ws, dict(type="response.cancel", event_id="cancel",
                                        response_id=response_id))
                if kind == "response.done" and event["response"]["id"] == report.get("cancel", {}).get("id"):
                    report["cancel"]["status"] = event["response"]["status"]
            elif kind == "input_audio_buffer.cleared":
                check(event, sample_start=len(rows) * RATE)
                if processed_count != len(rows) or responses.active or expected_errors:
                    raise ValueError(f"incomplete replay after {processed_count} units, "
                                     f"missing errors {sorted(expected_errors)}")
                return

    tasks = [asyncio.create_task(fn()) for fn in (caller, reader)]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        report["elapsed_s"] = time.monotonic() - start
        report["processed_count"] = processed_count
        report["chunks"] = responses.player.chunks
        report["output_sha256"] = responses.sha.hexdigest()


async def run_case(args, name):
    from websockets.asyncio.client import connect

    synthetic = name in ("legacy", "reject", "probe")
    tools = name in ("tool-control", "tool-correct")
    if tools:
        steps = socket_tools.fixture(args.fc_wav, SECOND)
    elif synthetic:
        steps = probe(name)
    else:
        if not args.fixtures:
            raise ValueError(f"{name} requires --fixtures")
        steps = list(fixture(args.fixtures, name, args.repeat))
    report = dict(case=name, mode=args.mode, paced=not args.fast, provider=args.label, lead_ms=0,
                  rejections={}, calls=[], units=[], input_sha256=digest(b"".join(p for p, _ in steps)))
    path = args.out / name
    wav = wave.open(str(path) + ".wav", "wb") if args.wav else None
    if wav:
        wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
    try:
        start = time.monotonic()
        async with connect(args.url, open_timeout=120, proxy=None) as ws:
            greeting = await receive(ws)
            check(greeting, type="session.created")
            session = greeting["session"]
            report.update(connect_to_ready_ms=(time.monotonic()-start)*1000,
                          model=session.get("model"), duplex=session.get("duplex"))
            check(session.get("duplex", {}), unit_samples=RATE, annotations=True)
            if name != "legacy":
                config = {"output_modalities": [args.mode]}
                if args.instructions:
                    config["instructions"] = args.instructions
                if tools:
                    config["tools"] = [socket_tools.WEATHER]
                report["session_update_sha256"] = digest(json.dumps(config).encode())
                await send(ws, dict(type="session.update", session=config))
                settings = await receive(ws)
                if settings["type"] == "error":
                    raise ValueError(settings["error"])
                check(settings, type="session.updated")
                check(settings["session"], output_modalities=[args.mode])
            if name == "reject":
                await negative(ws, report)
            await stream(ws, args, name, steps, report, Responses(args.mode, wav))
            if name == "reject":
                await reject_mode_change(ws, report)
                await check_clear(ws, report)
            if tools:
                socket_tools.verify(report)
            report["completed"] = True
    except Exception as error:
        report.update(completed=False, failure=str(error))
        raise
    finally:
        if wav:
            wav.close()
        Path(str(path) + ".json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    text = "".join(u.get("reply", {}).get("text", "") for u in report["units"])
    samples = sum(c["samples"] for c in report["chunks"])
    print(name, report["processed_count"], "units", samples, "samples", text, flush=True)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    parser.add_argument("--fixtures", type=Path, help="directory generated by mixed.py")
    parser.add_argument("--fc-wav", type=Path, help="frames/request.wav for tool-control or tool-correct")
    parser.add_argument("--instructions", help="session instructions before audio begins")
    parser.add_argument("--out", type=Path, required=True, help="new directory for JSON traces")
    parser.add_argument("--label", help="build, quant and other relevant server options")
    parser.add_argument("--cases", nargs="+", default=["legacy", "reject", "probe"],
                        help="legacy, reject, probe or case names under --fixtures")
    parser.add_argument("--fast", action="store_true", help="skip the 20 ms packet clock")
    parser.add_argument("--mode", choices=["audio", "text"], default="audio")
    parser.add_argument("--repeat", type=int, default=1, help="cycles per mixed fixture in one session")
    parser.add_argument("--cancel", action="store_true", help="race the first response with cancel")
    parser.add_argument("--no-vision", action="store_true", help="expect disabled picture status")
    parser.add_argument("--wav", action="store_true", help="also save concatenated assistant PCM")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    if len(set(args.cases)) != len(args.cases) or any(
            Path(c).name != c or c in ("", ".", "..") for c in args.cases):
        parser.error("supply unique case names")
    args.out.mkdir(parents=True, exist_ok=False)
    for name in args.cases:
        await run_case(args, name)


if __name__ == "__main__":
    asyncio.run(main())
