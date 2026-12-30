#!/usr/bin/env python3
"""Exercise delayed tool results on either side of 15 minutes of observation."""
import argparse
import asyncio
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from quiet import INSTRUCTIONS, replay, socket_tools


def observation(args):
    # Preserve the walk's samples, typed notes and on-time pictures. All 900
    # seconds are quiet, even through the original forced-speaking intervals.
    if args.fixtures:
        for i, (pcm, event) in enumerate(replay.fixture(args.fixtures, "walk"), 1):
            if i > args.seconds:
                break
            entry = {"listen": True}
            if "text" in event:
                entry["text"] = event["text"]
            if event.get("image_seq") == i and "image" in event:
                entry.update(image_seq=24 + i, image=event["image"])
            yield pcm, entry
        if i < args.seconds:
            raise ValueError("walk is shorter than requested interval")
    else:
        for _ in range(args.seconds):
            yield replay.SILENCE, {"listen": True}


async def receive(ws):
    event = await replay.receive(ws)
    if event["type"] == "error":
        raise ValueError(event["error"])
    return event


async def reject(ws, call_id):
    await replay.send(ws, socket_tools.output(call_id, "stale"))
    event = await replay.receive(ws)
    replay.check(event, type="error")
    replay.check(event["error"], type="invalid_request_error", event_id="stale")


async def unit(ws, seq, pcm, entry, start, responses, report):
    row = replay.describe(seq, pcm, entry)
    if msg := replay.annotation(seq, entry):
        row["event_id"] = msg["event_id"]
        if "capture_ms" in msg:
            row["capture_ms"] = msg["capture_ms"]
        await replay.send(ws, msg)
        ack = await receive(ws)
        replay.check(ack, type="input_audio_buffer.annotated")
        replay.metadata(ack, row)
        row["annotated_s"] = time.monotonic() - start
        if msg["type"] == "conversation.item.create":
            replay.check(await receive(ws), type="conversation.item.created")
    await replay.send(ws, dict(type="input_audio_buffer.append", audio=replay.encode(pcm)))
    event = await receive(ws)
    replay.check(event, type="input_audio_buffer.processed")
    replay.processed(event, row, "endurance", True)
    row.update(processed_s=time.monotonic() - start, processed=event)
    report["units"].append(row)
    if row["listen"]:
        return
    # A barrier after a whole unit discards zero samples. The next quiet
    # annotation itself acts as a barrier and rejects any unsolicited output.
    await replay.send(ws, dict(type="input_audio_buffer.clear"))
    while True:
        event = await receive(ws)
        if event["type"] == "input_audio_buffer.cleared":
            replay.check(event, sample_start=seq * replay.RATE)
            if responses.active:
                raise ValueError("unfinished response")
            return
        now = time.monotonic() - start
        if not event["type"].startswith("response."):
            raise ValueError(f"unexpected event {event['type']}")
        responses.event(event, row, now)
        if event["type"] == "response.output_item.done" and event["item"]["type"] == "function_call":
            item = event["item"]
            call_id = item["call_id"]
            if not call_id or any(c["id"] == call_id for c in report["calls"]):
                raise ValueError("missing or duplicate call ID")
            if item["name"] != "get_weather":
                raise ValueError("unexpected tool name")
            report["calls"].append(dict(id=call_id, seq=seq, name=item["name"],
                                        arguments=json.loads(item["arguments"])))


async def session(args, report, request, reset, stale):
    from websockets.asyncio.client import connect

    async with connect(args.url, proxy=None, open_timeout=120) as ws:
        greeting = await receive(ws)
        replay.check(greeting, type="session.created")
        replay.check(greeting["session"]["duplex"], unit_samples=replay.RATE, annotations=True)
        report["model"] = greeting["session"].get("model")
        config = dict(instructions=INSTRUCTIONS, output_modalities=[args.mode],
                      tools=[socket_tools.WEATHER])
        await replay.send(ws, dict(type="session.update", session=config))
        ack = await receive(ws)
        replay.check(ack, type="session.updated")
        replay.check(ack["session"], output_modalities=[args.mode])
        await reject(ws, stale)
        report["stale_rejected"] = stale
        steps = list(request)
        if not reset:
            steps.extend(observation(args))
            steps.append((replay.SILENCE, {"text": "Please check the weather in Oslo right now. Use get_weather."}))
            steps.extend([(replay.SILENCE, {})] * 23)
        responses = replay.Responses(args.mode, None)
        start = time.monotonic()
        for seq, (pcm, entry) in enumerate(steps, 1):
            if not args.fast:
                await asyncio.sleep(max(0, start + seq - time.monotonic()))
            for call in report["calls"]:
                offset = seq - call["seq"]
                if offset == 2 and not entry:
                    entry = {"text": "While we wait, what is two plus two?"}
                if offset == 8:
                    result = socket_tools.output(call["id"], "result")
                    if seq > 24:
                        result["item"]["output"] = '{"forecast":"rain","internal":"ZXR948"}'
                    await replay.send(ws, result)
                    ack = await receive(ws)
                    replay.check(ack, type="conversation.item.created")
                    replay.check(ack["item"], type="function_call_output", call_id=call["id"],
                                 output=result["item"]["output"])
                    call["result_seq"] = seq
                    await reject(ws, call["id"])
                    call["duplicate_rejected"] = True
            await unit(ws, seq, pcm, entry, start, responses, report)
            if seq % 60 == 0:
                print(seq, "units, context", report["units"][-1]["processed"]["context_tokens"],
                      "elapsed", round(time.monotonic() - start, 2), flush=True)


def score(report, seconds, reset):
    rows = report["units"]
    cells = [row["processed"]["context_tokens"] for row in rows]
    report["summary"] = dict(processed=len(rows), first=cells[0] if cells else None,
                             peak=max(cells, default=None), last=cells[-1] if cells else None,
                             drops=sum(b < a for a, b in zip(cells, cells[1:])),
                             images=sum("image_sha256" in row for row in rows),
                             elapsed_s=rows[-1]["processed_s"] if rows else 0)
    expected = [("Paris", 0)]
    if not reset and len(rows) > seconds + 24:
        expected.append(("Oslo", seconds + 24))
    answers = []
    for city, start in expected:
        calls = [c for c in report["calls"] if start < c["seq"] <= start + 24]
        if len(calls) != 1:
            raise ValueError(f"{city} expected one request")
        call = calls[0]
        replay.check(call, name="get_weather", arguments={"city": city},
                     duplicate_rejected=True, result_seq=call["seq"] + 8)
        text = "".join(u.get("reply", {}).get("text", "") for u in rows[call["result_seq"] - 1:start + 24])
        forecast = "snow" if city == "Paris" else "rain"
        match = re.search(rf"\b{forecast}(?:ing|y|fall)?\b", text, re.I)
        answers.append(dict(city=city, expected=forecast, forecast=bool(match)))
    report["summary"]["answers"] = answers
    text = "".join(u.get("reply", {}).get("text", "") for u in rows)
    if any(v in text for v in ("<think", "<tool", "<function", "get_weather", "ZXR948",
                               "{", "}", *(c["id"] for c in report["calls"]))):
        raise ValueError("private marker in answer")


async def run(args):
    request = socket_tools.fixture(args.fc_wav, replay.SECOND)
    result = dict(seconds=args.seconds, mode=args.mode, paced=not args.fast,
                  walk=bool(args.fixtures), expect_full=args.expect_full)
    failures = []
    stale = "unknown"
    with args.out.open("x") as output:
        for name in ("long", "reset"):
            report = result[name] = dict(units=[], calls=[])
            try:
                await session(args, report, request, name == "reset", stale)
            except Exception as error:
                report["failure"] = str(error)
            if report["calls"]:
                stale = report["calls"][-1]["id"]
            try:
                score(report, args.seconds, name == "reset")
                if name == "long" and args.expect_full:
                    if "context_full" not in report.get("failure", ""):
                        raise ValueError("expected explicit context_full")
                elif "failure" in report:
                    raise ValueError(report["failure"])
                if name == "reset" and report["summary"]["first"] != result["long"]["summary"]["first"]:
                    raise ValueError("first context occupancy changed after reset")
            except (ValueError, KeyError) as error:
                failures.append(f"{name} {error}")
            print(name, report.get("summary"), report.get("failure", ""), flush=True)
        result["failures"] = failures
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    parser.add_argument("--fc-wav", type=Path, required=True, help="frames/request.wav")
    parser.add_argument("--fixtures", type=Path, help="mixed.py --long fixture root")
    parser.add_argument("--seconds", type=int, default=900)
    parser.add_argument("--fast", action="store_true", help="unpaced whole units")
    parser.add_argument("--expect-full", action="store_true", help="require an explicit context_full error")
    parser.add_argument("--mode", choices=["audio", "text"], default="text")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    url = urlsplit(args.url)
    if (url.scheme != "ws" or url.hostname != "127.0.0.1" or not url.port or url.port == 8731
            or url.path != "/v1/realtime" or args.seconds < 1):
        parser.error("use a dedicated loopback Gufo test port and positive --seconds")
    asyncio.run(run(args))
