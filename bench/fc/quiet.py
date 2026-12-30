#!/usr/bin/env python3
"""Exercise delayed function output during quiet observation on Gufo /v1/realtime."""
import argparse
import asyncio
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import socket_replay as replay
import socket_tools

# All sequences below are one-based. The first six seconds allow for the
# synthetic request and two more for the follow-up before observation.
QUIET = range(9, 15)
NOTE, PICTURE, RELEASE = 10, 12, 15
INSTRUCTIONS = (
    "You are a concise English voice assistant. Use get_weather once for a weather request. "
    "Answer other questions while waiting. Follow the latest user correction. "
    "Never read tool markup or internal fields aloud. Speak in this voice.\n"
)


def plan(steps, image):
    steps = list(steps)
    for seq in QUIET:
        steps[seq - 1] = (steps[seq - 1][0], {"listen": True})
    steps[NOTE - 1][1]["text"] = "Remember the code word maple for later."
    steps[PICTURE - 1][1].update(image_seq=PICTURE, image=image)
    steps[RELEASE - 1] = (replay.SILENCE, {"text": (
        "You may speak now. What was the code word, what color was the ball on the desk, "
        "and what forecast did you receive for Paris? Answer briefly. No more lookups."
    )})
    return steps


def score(report):
    """Distinguish protocol failures from words missing in a valid response."""
    socket_tools.verify(report)
    tool = report["tool"]
    units = report["units"]
    seq = tool["result_seq"]
    if not (seq == tool["seq"] + 8 and seq in QUIET and
            units[seq - 2]["processed_s"] <= tool["accepted_s"] <= units[seq - 1]["processed_s"]):
        raise ValueError("the delayed result was not acknowledged during quiet observation")
    for n in QUIET:
        row = units[n - 1]
        if not row["listen"] or row.get("reply") or row["processed"]["decision"] != "listen":
            raise ValueError(f"unexpected output or decision in quiet unit {n}")
    replay.check(units[NOTE - 1]["processed"], text_accepted=True)
    replay.check(units[PICTURE - 1]["processed"], image_status="accepted",
                 image_id=f"picture-{PICTURE}", capture_ms=(PICTURE - 1) * 1000)
    if len(report["calls"]) != 1 or report["calls"][0]["id"] != tool["id"]:
        raise ValueError("expected one correlated request")
    replies = [u["reply"] for u in units[RELEASE - 1:] if "reply" in u]
    words = "".join(r["text"] for r in replies).strip()
    if any(s in words.casefold() for s in ("<think", "<function", "<tool", "zxr948", "get_weather")):
        raise ValueError("private marker in answer")
    signal = any(c["seq"] >= RELEASE and c["sound_start_s"] is not None
                 for c in report["chunks"])
    return dict(quiet_units=len(QUIET), result_seq=seq, release_seq=RELEASE,
                resumed=signal if report["mode"] == "audio" else bool(words),
                samples=sum(r["samples"] for r in replies),
                answer=words, typed=bool(re.search(r"\bmaple\b", words, re.I)),
                camera=bool(re.search(r"\bred\b", words, re.I)),
                forecast=bool(re.search(r"\bsnow(?:ing|y|fall)?\b", words, re.I)))


async def run(args):
    from websockets.asyncio.client import connect

    steps = plan(socket_tools.fixture(args.fc_wav, replay.SECOND), args.camera.read_bytes())
    report = dict(case="tool-quiet", mode=args.mode, paced=not args.fast, provider=args.label,
                  rejections={}, calls=[], units=[], input_sha256=replay.digest(b"".join(p for p, _ in steps)))
    with args.out.open("x") as output:
        try:
            async with connect(args.url, open_timeout=120, proxy=None) as ws:
                greeting = await replay.receive(ws)
                replay.check(greeting, type="session.created")
                replay.check(greeting["session"]["duplex"], unit_samples=replay.RATE, annotations=True)
                report["model"] = greeting["session"].get("model")
                config = dict(tools=[socket_tools.WEATHER], instructions=INSTRUCTIONS,
                              output_modalities=[args.mode])
                report["session_update_sha256"] = replay.digest(json.dumps(config).encode())
                await replay.send(ws, dict(type="session.update", session=config))
                ack = await replay.receive(ws)
                replay.check(ack, type="session.updated")
                replay.check(ack["session"], output_modalities=[args.mode])
                # Keep the control's request, unrelated math question and
                # result timing. The only added inputs are the quiet interval
                # and the release question. No function is ever executed.
                await replay.stream(ws, args, "tool-control", steps, report,
                                    replay.Responses(args.mode, None))
            report["score"] = score(report)
            report["completed"] = True
        except Exception as error:
            report.update(completed=False, failure=str(error))
            raise
        finally:
            json.dump(report, output, ensure_ascii=False, indent=2)
            output.write("\n")
    print(json.dumps(report["score"], ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    parser.add_argument("--camera", type=Path, required=True, help="bench/scenes.py camera/0.png")
    parser.add_argument("--fc-wav", type=Path, required=True, help="fixtures.sh frames/request.wav")
    parser.add_argument("--mode", choices=["audio", "text"], default="text")
    parser.add_argument("--fast", action="store_true", help="skip 20 ms packet pacing")
    parser.add_argument("--label")
    parser.add_argument("--out", type=Path, required=True, help="new report file")
    parser.set_defaults(cancel=False, no_vision=False)
    asyncio.run(run(parser.parse_args()))
