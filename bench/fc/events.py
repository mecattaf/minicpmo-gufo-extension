#!/usr/bin/env python3
"""Replay two application updates and a delayed tool result on a dedicated Gufo socket.

Run from the extension root with a local function-capable server, the
bench/fc/fixtures.sh request and a synthetic camera frame from mixed.py.

  python3 bench/fc/events.py --fc-wav frames/request.wav \
    --camera mixed-fixtures/assets/camera/0.png --mode audio --cut --out new.json

Use --no-vision instead of --camera on a server with vision disabled.
The first, unpaced connection exercises rejection, deferral and disconnect.
The second sends 24 seconds of synthetic input in 20 ms packets. Use --fast
to skip pacing, or omit --cut to keep any queued audio. No device or tool
is opened. The report keeps IDs, counters and keyword checks, no payloads.
"""
import argparse
import asyncio
import json
from pathlib import Path
import re
import time
import traceback
from urllib.parse import urlsplit

from endurance import unit
from quiet import INSTRUCTIONS, RELEASE, replay, socket_tools


CORRECTION = 6
QUIET = range(CORRECTION, RELEASE)
FIRST, SECOND = "job-01", "job-02"
UPDATE = "input_audio_buffer.event"
QUEUED = "input_audio_buffer.event_queued"
PROCESSED = "input_audio_buffer.processed"


class Violation(ValueError):
    """Fixed diagnostic only. Never include a server message or private payload."""


def require(condition, diagnostic):
    if not condition:
        raise Violation(diagnostic)


def update(key, text):
    return dict(type=UPDATE, event_id=key, text=text)


def queued(event, key):
    replay.check(event, type=QUEUED, client_event_id=key)
    require(event.keys() <= {"type", "event_id", "client_event_id"}, "unexpected queue receipt data")


async def reject(ws, msg):
    await replay.send(ws, msg)
    event = await replay.receive(ws)
    replay.check(event, type="error")
    key = msg.get("event_id")
    if not key or "\0" in key or len(key.encode()) > 512:
        key = None
    replay.check(event["error"], type="invalid_request_error", event_id=key)
    require("unpublished-sentinel" not in json.dumps(event), "payload in rejection")
    return event["error"]["code"]


def consumption(receipt, events=(), results=(), slices=0):
    replay.check(receipt, type=PROCESSED, consumed_events=list(events),
                 consumed_results=list(results), image_max_slices=slices)
    require(type(receipt["image_max_slices"]) is int, "invalid image slice receipt")
    permitted = ("type event_id client_event_id sample_start sample_end text_accepted listen_only "
                 "interrupt capture_ms image_id seq frame_id turn_id context_tokens decision turn_end "
                 "image_status image_max_slices decision_ms total_ms consumed_events consumed_results")
    require(receipt.keys() <= set(permitted.split()), "unexpected data in consumption receipt")


def capabilities(event, args, tools):
    replay.check(event, type="session.updated" if tools else "session.created")
    session = event["session"]
    caps = session.get("duplex", {})
    require("application_events" in caps, "application events unavailable on this provider")
    replay.check(caps, annotations=True, unit_samples=replay.RATE, interrupt=True,
                 application_events=tools, tool_receipts=tools, vision=not args.no_vision,
                 image_default_slices=0 if args.no_vision else 1,
                 image_max_slices=0 if args.no_vision else args.slice_cap)
    require(sorted(caps["output_modalities"]) == ["audio", "text"], "wrong provider modalities")
    if tools:
        replay.check(session, output_modalities=[args.mode])
    return session["model"]


async def configure(ws, args):
    model = capabilities(await replay.receive(ws), args, False)
    await reject(ws, update("ordinary", "unpublished-sentinel"))
    config = dict(tools=[socket_tools.WEATHER], instructions=INSTRUCTIONS, output_modalities=[args.mode])
    await replay.send(ws, dict(type="session.update", session=config))
    require(capabilities(await replay.receive(ws), args, True) == model, "model changed at session update")
    return model


async def preflight(ws, args, steps, result):
    """Disconnect with a live call and seven unconfirmed updates."""
    result["model"] = await configure(ws, args)
    invalid = {
        "no-id": dict(type=UPDATE, text="unpublished-sentinel"),
        "empty-id": update("", "unpublished-sentinel"),
        "nul-id": update("a\0b", "unpublished-sentinel"),
        "long-id": update("é" * 33, "unpublished-sentinel"),
        "no-body": dict(type=UPDATE, event_id="no-body"),
        "empty": update("empty", ""),
        "nul": update("nul", "unpublished-sentinel\0"),
        "type": update("wrong-type", 123),
        "oversized": update("oversized", "é" * 512 + "a"),
        "annotation": dict(update("combined", "unpublished-sentinel"), sample_start=0),
    }
    rejected = result["rejections"] = {}
    for key, msg in invalid.items():
        result["phase"] = f"reject-{key}"
        rejected[key] = await reject(ws, msg)

    result["phase"] = "initial-request"
    previous = dict(units=[], calls=[])
    player = replay.Responses(args.mode, None)
    start = time.monotonic()
    for seq, (pcm, entry) in enumerate(steps[:6], 1):
        await unit(ws, seq, pcm, entry, start, player, previous)
        consumption(previous["units"][-1]["processed"])
    calls = previous["calls"]
    require(len(calls) == 1 and calls[0]["arguments"] == {"city": "Paris"}, "missing first Paris call")
    old_id = calls[0]["id"]
    result["phase"] = "queue"
    slots = ["one", "two", FIRST, "four", "five", "six", "seven", "é" * 32]
    for key in slots:
        msg = update(key, "é" * 512 if key == slots[-1] else "Old job tag GJL811.")
        await replay.send(ws, msg)
        queued(await replay.receive(ws), key)
    rejected["queue-full"] = await reject(ws, update("retry", "unpublished-sentinel"))
    await replay.send(ws, dict(type="input_audio_buffer.clear"))
    replay.check(await replay.receive(ws), type="input_audio_buffer.cleared", sample_start=6 * replay.RATE)
    # First a typed unit, then an interrupt. Both must leave the FIFO alone.
    for seq, (entry, expected) in enumerate([
        (dict(text="Wait quietly."), []), (dict(interrupt=True), []),
        ({}, slots[:1]), ({}, slots[1:2]),
    ], 7):
        await unit(ws, seq, replay.SILENCE, dict(entry, listen=True), start, player, previous)
        consumption(previous["units"][-1]["processed"], expected)
    rejected["duplicate-consumed"] = await reject(ws, update("one", "unpublished-sentinel"))
    rejected["duplicate-pending"] = await reject(ws, update(FIRST, "unpublished-sentinel"))
    await replay.send(ws, update("retry", "Another job is waiting."))
    queued(await replay.receive(ws), "retry")
    result["preflight"] = dict(ordinary_rejected=True, call_id=old_id, deferred=[7, 8],
                               consumed=[[9, "one"], [10, "two"]], pending_at_disconnect=7,
                               rejected_id_retry_queued=True)
    return old_id


def plan(steps, camera, cut):
    steps = list(steps)
    for seq in QUIET:
        entry = {"listen": True}
        if seq == CORRECTION:
            entry["text"] = "Correction. Stop answering and remember my code word maple for later."
            if cut:
                entry["interrupt"] = True
            if camera:
                entry.update(image_seq=seq, image=camera, slices=1)
        steps[seq - 1] = (steps[seq - 1][0], entry)
    ball = "the color of the ball on the desk, " if camera else ""
    steps[RELEASE - 1] = (replay.SILENCE, {"text": (
        "You may answer now. Give my code word, the inspection status color, the delivery animal, "
        + ball + "and the Paris forecast. Answer briefly, in order. No more lookups."
    )})
    return steps


async def deliver(active, owner, call_id):
    """A late callback must never follow a public ID onto a new conversation."""
    if owner is not active:
        return False
    await replay.send(owner, socket_tools.output(call_id, "late-callback"))
    return True


class Updates:
    def __init__(self, owner, old_id):
        self.owner = owner
        self.old_id = old_id
        self.updates = {}

    async def before_unit(self, ws, report, seq, now):
        tool = report.get("tool", {})
        if seq == CORRECTION:
            require(tool.get("id") == self.old_id and "result_seq" not in tool,
                    "expected a reused call ID while the new request was pending")
            require(not await deliver(ws, self.owner, self.old_id), "callback crossed sessions")
            key, text = FIRST, "The inspection status color is green."
        elif seq == tool.get("result_seq"):
            require(seq in QUIET and seq > CORRECTION + 1, "result outside expected quiet interval")
            key, text = SECOND, "The delivery animal is a tiger."
        else:
            return
        self.updates[key] = dict(sent_seq=seq, sent_s=now)
        await replay.send(ws, update(key, text))

    def received(self, event, count, now):
        if event["type"] == "error":
            require("ZXR948" not in json.dumps(event), "tool payload in rejection")
        elif event["type"] == QUEUED:
            key = event["client_event_id"]
            queued(event, key)
            record = self.updates.get(key)
            require(record is not None and "queued_s" not in record and count + 1 == record["sent_seq"],
                    "missing, misordered or duplicate queue receipt")
            record["queued_s"] = now
        elif event["type"] == PROCESSED:
            for key in event["consumed_events"]:
                record = self.updates.get(key)
                require(record is not None and "queued_s" in record and "consumed_seq" not in record,
                        "event consumed twice or without a queue receipt")
                record.update(consumed_seq=count + 1, consumed_s=now)


def playback(chunks, correction_s, cut):
    """Count what a local cut removes from an immediate simulated PCM queue."""
    queued_samples = late_samples = 0
    for chunk in chunks:
        if chunk["seq"] >= CORRECTION:
            continue
        if chunk["arrival_s"] >= correction_s:
            late_samples += chunk["samples"]
        else:
            start = chunk["arrival_s"] + chunk["queue_s"]
            played = max(0, round((correction_s - start) * replay.RATE))
            queued_samples += max(0, chunk["samples"] - played)
    stale = queued_samples + late_samples
    return dict(queued_at_correction=queued_samples, later_old_samples=late_samples,
                simulated_drop_samples=stale if cut else 0, simulated_stale_samples=0 if cut else stale)


def score(report, updates, vision, cut):
    """Only transport and privacy violations fail the run. Recall is a keyword test."""
    socket_tools.verify(report)
    rows, tool = report["units"], report["tool"]
    seq = tool["result_seq"]
    require(len(rows) == report["processed_count"] == 24 and len(report["calls"]) == 1,
            "incomplete replay or unexpected additional call")
    require(seq == tool["seq"] + 8 and seq in QUIET and seq > CORRECTION + 1 and
            tool["question_seq"] < CORRECTION and
            tool["sent_s"] <= tool["accepted_s"] <= rows[seq-1]["processed_s"] and
            rows[seq-2]["processed_s"] <= tool["accepted_s"], "invalid tool timing")
    require(list(updates) == [FIRST, SECOND], "expected exactly two updates")
    for key, sent, consumed in [(FIRST, CORRECTION, CORRECTION + 1), (SECOND, seq, seq)]:
        item = updates[key]
        require(item.get("sent_seq") == sent and item.get("consumed_seq") == consumed and
                rows[sent-2]["processed_s"] <= item["queued_s"] <= rows[sent-1]["processed_s"] and
                item["sent_s"] <= item["queued_s"] <= item["consumed_s"] == rows[consumed-1]["processed_s"],
                "unexpected application delivery order")
    for i, row in enumerate(rows, 1):
        m = row["processed"]
        expected = [FIRST] if i == CORRECTION + 1 else [SECOND] if i == seq else []
        consumption(m, expected, [tool["id"]] if i == seq else [], int(i == CORRECTION and vision))
        require(row["listen"] == (i in QUIET), "unexpected quiet interval")
        if i in QUIET:
            require(m["decision"] == "listen" and "reply" not in row, "unexpected quiet output")
        if "reply" in row:
            require(row["reply"]["status"] == "completed", "unexpectedly cancelled response")
    correction = rows[CORRECTION-1]["processed"]
    replay.check(correction, text_accepted=True, interrupt=cut, capture_ms=(CORRECTION-1)*1000,
                 image_id=f"picture-{CORRECTION}" if vision else None,
                 image_status="accepted" if vision else "none")
    words = [r.get("reply", {}).get("text", "") for r in rows]
    require(not any(marker in "".join(words).casefold() for marker in
                    ("<think", "<function", "<tool", "zxr948", "gjl811", "get_weather", FIRST, SECOND,
                     tool["id"].casefold())), "private marker in answer")
    answer = "".join(words[RELEASE-1:])
    signal = next((c["sound_start_s"] for c in report["chunks"]
                   if c["seq"] >= RELEASE and c["sound_start_s"] is not None), None)
    if report["mode"] == "text":
        require(not report["chunks"], "text-only run contained audio")

    def match(pattern):
        return bool(re.search(r"\b(?:" + pattern + r")\b", answer, re.I))

    result = dict(quiet_units=len(QUIET), release_seq=RELEASE, calls=len(report["calls"]),
                  math=bool(re.search(r"\b(four|4)\b", "".join(words[:CORRECTION-1]), re.I)),
                  resumed=signal is not None if report["mode"] == "audio" else bool(answer.strip()),
                  typed=match("maple"), first_update=match("green"), second_update=match("tiger"),
                  camera=match("red") if vision else None, forecast=match(r"snow(?:ing|y|fall)?"),
                  samples_after_release=sum(c["samples"] for c in report["chunks"] if c["seq"] >= RELEASE),
                  correction_seq=CORRECTION, result_seq=seq)
    if report["paced"]:
        completion = [r.get("reply", {}).get("done_s", r["processed_s"]) - r["seq"] for r in rows]
        result.update(peak_send_drift_ms=round(max(r["max_send_lag_ms"] for r in rows), 2),
                      peak_lag_ms=round(1000*max(completion), 2), late_units=sum(t > 1 for t in completion))
        # Prefix match times use the same release boundary as the clock.
        # Publish timings only, never the underlying application data.
        prefix = ""
        result["first_fact_ms"] = None
        for row in rows[RELEASE-1:]:
            reply = row.get("reply", {})
            for offset, at in reply.get("offsets", []):
                if result["first_fact_ms"] is None and re.search(
                        r"\b(maple|green|tiger|snow(?:ing|y|fall)?" + ("|red" if vision else "") + r")\b",
                        prefix + reply["text"][:offset], re.I):
                    result["first_fact_ms"] = round(1000*(at-RELEASE), 2)
            prefix += reply.get("text", "")
        if report["mode"] == "audio":
            result["release_signal_ms"] = round(1000*(signal-RELEASE), 2) if signal is not None else None
            result["playback"] = playback(report["chunks"], updates[FIRST]["sent_s"], cut)
    return result


async def run(args, result):
    from websockets.asyncio.client import connect

    result.update(provider=args.label, phase="preflight")
    if args.legacy:
        async with connect(args.url, open_timeout=120, proxy=None) as ws:
            greeting = await replay.receive(ws)
            replay.check(greeting, type="session.created")
            caps = greeting["session"].get("duplex", {})
            require("application_events" not in caps, "expected provider without events capability")
            result["legacy_rejection"] = await reject(ws, update("ordinary", "unpublished-sentinel"))
        return
    result.update(mode=args.mode, cut=args.cut, paced=not args.fast, vision=not args.no_vision)
    steps = socket_tools.fixture(args.fc_wav, replay.SECOND)
    async with connect(args.url, open_timeout=120, proxy=None) as previous:
        old_id = await preflight(previous, args, steps, result)
    result["phase"] = "reconnect"
    updates = Updates(previous, old_id)
    camera = args.camera.read_bytes() if args.camera else None
    if not args.no_vision:
        require(camera, "empty camera fixture")
    steps = plan(steps, camera, args.cut)
    report = dict(case="tool-events", mode=args.mode, paced=not args.fast, rejections={}, calls=[])
    async with connect(args.url, open_timeout=120, proxy=None) as ws:
        require(await configure(ws, args) == result["model"], "model changed across sockets")
        result["rejections"]["stale-result"] = await reject(ws, socket_tools.output(old_id, "stale"))
        result["phase"] = "replay"
        await replay.stream(ws, args, "tool-control", steps, report,
                            replay.Responses(args.mode, None), events=updates)
    result["phase"] = "verify"
    result["score"] = score(report, updates.updates, bool(camera), args.cut)
    result["rejections"].update(report["rejections"])
    result.update(reused_call_id=True, stale_callback_blocked_locally=True,
                  tool=report["tool"], updates=updates.updates, elapsed_s=round(report["elapsed_s"], 3))
    # Restrict evidence to the public control fields. No audio, pictures,
    # typed words, event bodies, function arguments, results or transcripts.
    keys = ("seq", "sample_start", "sample_end", "decision", "listen_only", "interrupt", "text_accepted",
            "image_id", "capture_ms", "image_status", "image_max_slices", "consumed_events", "consumed_results")
    result["receipts"] = [{k: row["processed"][k] for k in keys if k in row["processed"]}
                          for row in report["units"]]


def check_url(parser, url):
    try:
        port = urlsplit(url).port
    except ValueError:
        port = None
    if not port or port == 8731 or url != f"ws://127.0.0.1:{port}/v1/realtime":
        parser.error("use a dedicated loopback Gufo test port")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    parser.add_argument("--fc-wav", type=Path, help="frames/request.wav from fixtures.sh")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--camera", type=Path, help="mixed-fixtures/assets/camera/0.png")
    group.add_argument("--no-vision", action="store_true", help="server started without vision")
    parser.add_argument("--slice-cap", type=int, default=6, choices=range(1, 10), help="expected vision ceiling")
    parser.add_argument("--legacy", action="store_true", help="only check missing capabilities and rejection")
    parser.add_argument("--mode", choices=["audio", "text"], default="audio")
    parser.add_argument("--cut", action="store_true", help="interrupt with the correction and simulate local flush")
    parser.add_argument("--fast", action="store_true", help="skip the 20 ms packet clock")
    parser.add_argument("--label")
    parser.add_argument("--out", type=Path, required=True, help="new compact JSON file")
    parser.set_defaults(cancel=False)
    args = parser.parse_args()
    check_url(parser, args.url)
    if not args.legacy and not (args.fc_wav and (args.no_vision or args.camera)):
        parser.error("supply --fc-wav and either --camera or --no-vision")
    result = {"completed": False}
    with args.out.open("x") as output:
        try:
            asyncio.run(run(args, result))
            result.update(completed=True, phase="done")
        except Exception as error:
            result["failure"] = str(error) if isinstance(error, Violation) else type(error).__name__
            result["locations"] = [f"{Path(frame.filename).name}:{frame.lineno}"
                                   for frame in traceback.extract_tb(error.__traceback__)
                                   if Path(frame.filename).parent in (Path(__file__).parent, Path(__file__).parents[1])]
            raise SystemExit(f'{result.get("phase", "setup")} failed ({result["failure"]})') from None
        finally:
            json.dump(result, output, ensure_ascii=False, indent=2)
            output.write("\n")
    print(json.dumps(result.get("score", {"legacy": "rejected"})))


if __name__ == "__main__":
    main()
