#!/usr/bin/env python3
"""Hold paced conversations with the real model over Gufo's item events.

Sends messages, pictures, application messages and tool results while 24 kHz
audio keeps running in 40 ms packets. Checks that every accepted item gets one
conversation.item.consumed, after its created event and before the reply of
the same step. Prints one JSON report per case. All input is synthetic.
"""
import argparse
import asyncio
import base64
import io
import json
from pathlib import Path
import sys
import time

from PIL import Image
from websockets.asyncio.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mixed import say
from scenes import editor
from video_sweep import desktop

RATE, PACKET = 24000, 960
TOOL = {"type": "function", "name": "get_weather", "description": "Look up current weather in a city.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}
POLICY = "Please answer in English. Be concise."
TOOL_POLICY = ("You are a concise English voice assistant. Use get_weather once for a weather request. "
               "Answer other questions while waiting.")
READ = "What is the four digit value of build I D in the editor? Say just the digits."


def encode(image, kind="PNG"):
    out = io.BytesIO()
    image.save(out, kind)
    return out.getvalue()


def picture(data, detail=None, kind="png"):
    part = dict(type="input_image", image_url=f"data:image/{kind};base64," + base64.b64encode(data).decode())
    return dict(part, detail=detail) if detail else part


def words(text):
    return dict(type="input_text", text=text)


def item(key, role, *content):
    return dict(type="conversation.item.create",
                item=dict(id=key, type="message", role=role, content=list(content)))


class Case:
    """Speech and client events on one microphone clock, in seconds."""
    def __init__(self, seconds, tools=False, result_after=None, tail=4, mode="audio"):
        self.tools, self.result_after, self.tail, self.mode = tools, result_after, tail, mode
        self.pcm = bytearray(seconds * RATE * 2)
        self.events = []

    def speech(self, at, text):
        data, pos = say(text), round(at * RATE) * 2
        if pos + len(data) > len(self.pcm):
            raise ValueError("speech runs past the case")
        self.pcm[pos:pos + len(data)] = data
        return self

    def send(self, at, *events):
        self.events += [(at, e) for e in events]
        return self


def cases():
    screen = encode(editor())
    small = encode(Image.new("RGB", (320, 180), "#c02020"), "JPEG")
    job = words("The background job finished. It found 42 matches.")
    # The microphone and pictures behind the 1080p rows of bench/VIDEO.md.
    speed = {}
    for name, detail, stride in (("base", None, 0), ("low", "low", 1), ("high4", "high", 4), ("high", "high", 1)):
        case = Case(16, tail=20 if name == "high" else 4)
        case.speech(0, "Please count slowly from one through twenty.")
        for second in range(0, 16 if stride else 0, stride or 1):
            frame = encode(desktop(editor(), second))
            case.send(second + .1, item(f"frame_{second}", "user", picture(frame, detail)))
        speed["speed-" + name] = case
    return {
        "voice": Case(14).speech(0, "Hello. What is the capital of France?"),
        "count": Case(20).speech(0, "Please count slowly from one through ten."),
        "tool": Case(30, True, 6.3).speech(0, "Please check the weather in Paris, France, right now.")
                .speech(7.5, "What is two plus two?"),
        # Three pictures and an application message wait when the result arrives.
        "mixed": Case(22, True, 6.3).speech(0, "Please check the weather in Paris, France, right now.")
                .send(8.5, *(item(f"red_{i}", "user", picture(small, "low")) for i in range(3)),
                      item("note", "system", job)),
        # A message waits through a cancel and a cleared buffer.
        "cancel": Case(26).speech(0, "Please count slowly from one through twenty.")
                .send(8.4, dict(type="response.cancel"), item("note", "system", job),
                      dict(type="input_audio_buffer.clear"))
                .speech(13, "How many matches did the job find?"),
        # A new question right after the cancel replaces the old task.
        "redirect": Case(18).speech(0, "Please count slowly from one through twenty.")
                .send(8.6, dict(type="response.cancel"))
                .send(8.8, item("question", "user", words("What is two plus two? Just the number."))),
        "low": Case(14).send(2.3, item("screen", "user", picture(screen, "low"))).speech(3, READ),
        "high": Case(16).send(2.3, item("screen", "user", picture(screen, "high"))).speech(3, READ),
        "asked": Case(14).send(3.3, item("question", "user", words(READ), picture(screen, "high"))),
        # Control: without any item the model can start to talk into silence.
        "quiet": Case(20),
        "system": Case(24).speech(0, "Hello. I started a background job. I will wait for it.")
                .send(9.3, item("note", "system", job))
                .speech(14, "How many matches did the background job find?"),
        "systemtools": Case(20, True).send(2.3, item("note", "system", job))
                .speech(9, "How many matches did the background job find?"),
        "text": Case(14, mode="text").send(1.3, item("note", "system", job))
                .speech(2.5, "How many matches did the background job find?"),
        # Nothing asks for a reply. Several items share the steps.
        "silent": Case(12).send(1.3, *(item(f"red_{i}", "user", picture(small, kind="jpeg")) for i in range(3)),
                                item("name", "user", words("My project is called Coral.")),
                                item("note", "system", job)),
        "refused": Case(6).send(1.3,
                item("webp", "user", picture(encode(editor(), "WEBP"), kind="webp")),
                item("broken", "user", picture(b"not a picture")),
                item("link", "user", dict(type="input_image", image_url="https://example.com/a.png")),
                item("long", "user", words("x" * 2049)),
                item("fine", "user", words("My project is called Coral."))),
        **speed,
    }


def check(report, log):
    """Every accepted item is read once. Only a tool result may pass waiting messages."""
    kinds = [(e["type"], e.get("item_id") or e.get("item", {}).get("id")) for e in log]
    created = [key for kind, key in kinds if kind == "conversation.item.created"]
    consumed = [key for kind, key in kinds if kind == "conversation.item.consumed"]
    wrong = []
    if sorted(created) != sorted(consumed):
        wrong.append("not every accepted item was consumed once")
    for key in consumed:
        if kinds.index(("conversation.item.created", key)) > kinds.index(("conversation.item.consumed", key)):
            wrong.append(f"{key} consumed before created")
    messages = [key for key in consumed if not key.startswith("result_")]
    if [key for key in created if key in messages] != messages:
        wrong.append("consumed out of order")
    for before, after in zip(log, log[1:]):
        if (before["type"], after["type"]) == ("response.created", "conversation.item.consumed"):
            wrong.append("consumed after the response.created of its step")
    report.update(accepted=created, consumed=consumed, wrong=wrong)


async def run(url, name, case, label):
    async with connect(url, max_size=2**24, open_timeout=120) as ws:
        session = json.loads(await ws.recv())["session"]
        report = dict(case=name, label=label, duplex=session.get("duplex"),
                      item_features=session.get("item_features"))
        setup = dict(instructions=TOOL_POLICY if case.tools else POLICY, output_modalities=[case.mode])
        if case.tools:
            setup["tools"] = [TOOL]
        await ws.send(json.dumps(dict(type="session.update", session=setup)))
        first = json.loads(await ws.recv())
        if first["type"] != "session.updated":
            raise RuntimeError(first)
        start = time.monotonic()
        log, replies, calls, sent, speech = [], {}, [], 0.0, {}

        async def reader():
            async for raw in ws:
                e = json.loads(raw)
                kind, now = e["type"], round(time.monotonic() - start, 3)
                if kind in ("response.output_audio.delta", "response.output_audio_transcript.delta",
                            "response.output_text.delta"):
                    reply = replies[e["response_id"]]
                    if kind == "response.output_audio.delta":
                        data = base64.b64decode(e["delta"])
                        speech.setdefault(e["response_id"], bytearray()).extend(data)
                        reply["audio_ms"] += len(data) * 1000 // (2 * RATE)
                        reply.setdefault("first_audio_s", now)
                    else:
                        reply["text"] += e["delta"]
                    continue
                entry = dict(e, at_s=now)
                log.append(entry)
                if kind == "response.created":
                    replies[e["response"]["id"]] = dict(created_s=now, text="", audio_ms=0)
                elif kind == "response.done":
                    replies[e["response"]["id"]].update(done_s=now, status=e["response"]["status"])
                elif kind == "response.output_item.done" and e["item"]["type"] == "function_call":
                    calls.append((sent, e["item"]))

        task = asyncio.create_task(reader())
        todo, answered = sorted(case.events, key=lambda e: e[0]), 0
        for pos in range(0, len(case.pcm), PACKET * 2):
            sent = (pos // 2 + PACKET) / RATE
            await asyncio.sleep(max(0, start + sent - time.monotonic()))
            if task.done():
                break
            while todo and todo[0][0] <= sent:
                await ws.send(json.dumps(todo.pop(0)[1]))
            if case.result_after and answered < len(calls) and sent >= calls[answered][0] + case.result_after:
                call = calls[answered][1]
                answered += 1
                output = json.dumps(dict(city="Paris", forecast="snow"))
                await ws.send(json.dumps(dict(type="conversation.item.create", item=dict(
                    id=f"result_{answered}", type="function_call_output", call_id=call["call_id"], output=output))))
            await ws.send(json.dumps(dict(type="input_audio_buffer.append",
                                          audio=base64.b64encode(case.pcm[pos:pos + PACKET * 2]).decode())))
        await asyncio.sleep(case.tail)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    keep = ("conversation.item.created", "conversation.item.consumed", "response.created", "response.done", "error")
    report["events"] = [[e["at_s"], e["type"], e.get("item_id") or e.get("item", {}).get("id")
                         or e.get("error", {}).get("message") or e.get("response", {}).get("status")]
                        for e in log if e["type"] in keep]
    report["calls"] = [dict(after_s=at, name=c["name"], arguments=c["arguments"]) for at, c in calls]
    report["replies"] = list(replies.values())
    check(report, log)
    return report, b"".join(speech.values())


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    p.add_argument("--label", default="")
    p.add_argument("--wav", type=Path, help="write the model's speech as 24 kHz PCM16 to this folder")
    p.add_argument("--cases", nargs="+")
    args = p.parse_args()
    known = cases()
    for name in args.cases or known:
        print(f"[case] {name}", file=sys.stderr, flush=True)
        report, speech = await run(args.url, name, known[name], args.label)
        print(json.dumps(report, ensure_ascii=False), flush=True)
        if args.wav:
            args.wav.mkdir(parents=True, exist_ok=True)
            (args.wav / f"{args.label}-{name}.s16le").write_bytes(speech)
        await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
