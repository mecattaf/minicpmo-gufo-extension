#!/usr/bin/env python3
"""Speak over a pending tool call on a continuous voice socket.

Uses only the events proposed in gufo-org/gufo#2707, so it runs against
that host and the packaged one. Audio is paced at real time in 40 ms
packets. Tools are fake. See DUPLEX.md for the fixtures and results.
"""
import argparse, asyncio, base64, json, time, wave
from array import array
from pathlib import Path

RATE, PACKET = 24000, 960  # samples, 40 ms
TOOL = {"type": "function", "name": "get_weather", "description": "Look up current weather in a city.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}


FORECAST = {"Paris": "snow", "Berlin": "sunny"}
# Speech mixed in after the request, and seconds from a call to its result.
SPOKEN = {"tool": (None, 4.3), "correct": ("correction.wav", 8.3), "overlap": ("count.wav", 7.3)}


def load(path):
    if path.suffix == ".wav":
        with wave.open(str(path)) as w:
            assert (w.getnchannels(), w.getsampwidth()) == (1, 2), path
            x = array("h", w.readframes(w.getnframes())); step = w.getframerate() / RATE
        n = int((len(x) - 1) / step)
        return array("h", (round(x[int(i * step)] * (1 - i * step % 1) + x[int(i * step) + 1] * (i * step % 1))
                           for i in range(n))).tobytes()
    return path.read_bytes()


async def run(args, case):
    from websockets.asyncio.client import connect
    tools = case in SPOKEN
    pcm = load(args.request if tools else args.count)
    seconds = 30 if tools else 22
    if tools and SPOKEN[case][0]:
        pcm = pcm.ljust(int(args.speak_at * RATE) * 2, b"\0") + load(args.request.parent / SPOKEN[case][0])
    pcm = pcm[:seconds * RATE * 2].ljust(seconds * RATE * 2, b"\0")
    log, done, calls = [], [], []
    out = dict(case=case, label=args.label)
    async with connect(args.url, max_size=2**24) as ws:
        created = json.loads(await ws.recv())
        out["duplex"] = created["session"].get("duplex")
        session = {"instructions": args.instructions, "output_modalities": ["audio"]}
        if tools:
            session["tools"] = [TOOL]
        await ws.send(json.dumps({"type": "session.update", "session": session}))
        first = json.loads(await ws.recv())
        assert first["type"] == "session.updated", first
        start = time.monotonic()
        now = lambda: round(time.monotonic() - start, 3)
        replies = {}

        async def reader():
            async for raw in ws:
                e = json.loads(raw); kind = e["type"]
                rid = e.get("response_id") or e.get("response", {}).get("id")
                if kind == "response.created":
                    replies[rid] = dict(id=rid, created_s=now(), text="", audio_ms=0, chunks=0, calls=[])
                elif kind == "response.output_audio.delta":
                    r = replies[rid]; n = len(base64.b64decode(e["delta"])) // 2
                    r["audio_ms"] += round(n * 1000 / RATE); r["chunks"] += 1
                    r.setdefault("first_audio_s", now())
                    r["last_audio_s"] = now()
                elif kind == "response.output_audio_transcript.delta":
                    replies[rid]["text"] += e["delta"]
                elif kind == "response.output_item.done" and e["item"]["type"] == "function_call":
                    replies[rid]["calls"].append(dict(at_s=now(), **{k: e["item"][k] for k in ("call_id", "name", "arguments")}))
                    calls.append((sent, e["item"]["call_id"], json.loads(e["item"]["arguments"]).get("city", "")))
                elif kind == "response.done":
                    r = replies[rid]
                    r.update(done_s=now(), status=e["response"]["status"],
                             reason=(e["response"].get("status_details") or {}).get("reason"))
                    done.append(r)
                elif kind in ("error", "conversation.item.created", "session.updated"):
                    log.append(dict(at_s=now(), type=kind, error=(e.get("error") or {}).get("message"),
                                    call_id=e.get("item", {}).get("call_id")))

        sent = 0
        task = asyncio.create_task(reader())
        cancelled = False
        out["results"] = []
        for pos in range(0, len(pcm), PACKET * 2):
            due = start + (pos // 2 + PACKET) / RATE
            await asyncio.sleep(max(0, due - time.monotonic()))
            await ws.send(json.dumps({"type": "input_audio_buffer.append",
                                      "audio": base64.b64encode(pcm[pos:pos + PACKET * 2]).decode()}))
            sent = (pos // 2 + PACKET) / RATE
            if case == "cancel" and not cancelled and sent >= args.cancel_at:
                cancelled = True
                # Name the reply when one is open, as a client with IDs would.
                named = [r["id"] for r in replies.values() if "done_s" not in r][-1:]
                out["cancelled_id"] = named[0] if named else None
                await ws.send(json.dumps({"type": "response.cancel", **({"response_id": named[0]} if named else {})}))
                out["cancel_sent_s"] = now()
            for at, call_id, city in calls:
                # Land inside a unit, not on its edge.
                if sent < at + SPOKEN[case][1] or not sent % 1 or any(x["call_id"] == call_id for x in out["results"]):
                    continue
                forecast = next((v for k, v in FORECAST.items() if k in city), "unknown")
                out["results"].append(dict(call_id=call_id, city=city, forecast=forecast, sent_s=now(),
                                           partial_unit_ms=round(sent % 1 * 1000)))
                await ws.send(json.dumps({"type": "conversation.item.create", "item": {
                    "type": "function_call_output", "call_id": call_id, "output": json.dumps({**({"city": city} if args.echo else {}), "forecast": forecast})}}))
        await asyncio.sleep(2.5)
        task.cancel()
    out.update(responses=list(replies.values()), events=log)
    return out


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True); p.add_argument("--label", default="")
    p.add_argument("--count", type=Path, required=True); p.add_argument("--request", type=Path, required=True)
    p.add_argument("--instructions", required=True)
    p.add_argument("--cases", nargs="+", default=["voice", "cancel", "tool", "correct", "overlap"])
    p.add_argument("--cancel-at", type=float, default=8.4)
    p.add_argument("--speak-at", type=float, default=6.0)
    p.add_argument("--echo", action="store_true", help="name the city in each tool result")
    a = p.parse_args()
    for case in a.cases:
        print(json.dumps(await run(a, case), ensure_ascii=False), flush=True)
        await asyncio.sleep(1)

asyncio.run(main())
