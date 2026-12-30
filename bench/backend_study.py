#!/usr/bin/env python3
"""Verify consecutive unpaced Gufo speech replays against each server profile.

Pass a prefix like 'runs/study4base' and the video_sweep.py fixture folder.
The log is PREFIX.log and the captures are PREFIX-s1 through PREFIX-s3.
Each connection starts fresh. Time excludes model loading and socket setup.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re

from receipts import ms, record
from video_report import check_fixture, check_profile, rate, sessions


def graph_count(values):
    if not values:
        return None
    if len(values) != 16:
        raise ValueError("partial graph counters")
    captures = values[-1][0] - values[0][0]
    launches = values[-1][1] - values[0][1]
    if (any(not 0 <= c <= n for c, n in values)
            or any(not 0 <= b[0]-a[0] <= b[1]-a[1] for a, b in zip(values, values[1:]))):
        raise ValueError("inconsistent graph counters")
    # The first measurement might include prompt prefill. Count the following 15 units.
    return dict(captures=captures, launches=launches, reuses=launches-captures)


def components(lines):
    block = latest = None
    for line in lines:
        if m := re.search(r"\[mcpmo-apm\] iter=\d+ captures=(\d+) launches=(\d+)", line):
            latest = tuple(map(int, m.groups()))
        if m := re.search(r"\[prof\] encoder index=(\d+) .*?APM=([\d.]+)ms", line):
            if m[1] == "1":
                if block:
                    yield block
                block = dict(apm=[], ids=[], wave=[], talk=[], graphs=[], speech=[])
            if not block or int(m[1]) != len(block["apm"])+1:
                raise ValueError("encoder sequence")
            block["apm"].append(float(m[2]))
            if latest is not None:
                block["graphs"].append(latest)
                latest = None
        if not block:
            continue
        if m := re.search(r"\[speech\] unit=(\d+) count=(\d+) ids=([0-9a-f]+)", line):
            block["ids"].append(m.groups())
        if m := re.search(r"\[prof\] t2w .*?audio=([\d.]+)s t2w_ms=([\d.]+)", line):
            if float(m[1]) > 0:
                block["wave"].append(float(m[2]))
        if m := re.search(r"\[prof\] tts unit=(\d+) .*?n_audio=(\d+) talker_ms=([\d.]+)", line):
            block["speech"].append((m[1], m[2]))
            block["talk"].append(float(m[3]))
    if block:
        yield block


def summarize(prefix, fixtures, repeats):
    log = prefix.with_suffix(".log").read_text()
    cap, = re.findall(r"event=queue_budget kind=asr .*? cap=(\S+)", log)
    for i, frames, cost in zip(range(1, repeats+1), sessions(log.splitlines()),
                               components(log.splitlines()), strict=True):
        trace = prefix.parent / f"{prefix.name}-s{i}" / "video-base.json"
        data = json.loads(trace.read_text())
        r = record(trace)
        if (r["paced"] or r["units"] != 16 or r["mode"] != "audio" or r["images"]
                or r["case"] != "video-base" or data["calls"] or not r["samples"]
                or len(cost["apm"]) != 16 or len(cost["wave"]) < 5
                or not cost["ids"] or not cost["talk"] or r.get("cancelled_units")):
            raise ValueError(f"{trace} expected 16 unpaced counting units with speech")
        expected = [str(f["seq"]-1) for f in frames if f["decision"] == "speak"]
        if ([u for u, _, _ in cost["ids"]] != expected or
                [(u, n) for u, n, _ in cost["ids"]] != cost["speech"]):
            raise ValueError(f"{trace} speech token records disagree with profile")
        check_fixture(fixtures, "video-base", data, 0)
        for f, u in zip(frames, data["units"], strict=True):
            check_profile(trace, f, u)

        def ratio(tokens, clock):
            return rate(sum(f[tokens] for f in frames), sum(f[clock] for f in frames))

        yield dict(provider=r["provider"], trial=i, model=r["model"], cap=cap,
                   input_sha256=r["input_sha256"], output_sha256=r["output_sha256"],
                   session_update_sha256=r["session_update_sha256"], samples=r["samples"],
                   speech_id_trace=hashlib.sha256(json.dumps(cost["ids"]).encode()).hexdigest(),
                   text=r["text"], elapsed_s=r["elapsed_s"],
                   input_rtf=round(data["elapsed_s"]/16, 5),
                   output_ratio=round(data["elapsed_s"]*24000/r["samples"], 5),
                   first_pcm_ms=round(1000*data["chunks"][0]["arrival_s"], 2),
                   prefill_tps=ratio("prefill_tokens", "prefill_ms"),
                   decode_tps=ratio("generated_tokens", "decode_ms"),
                   apm_ms=ms(cost["apm"]), wave_ms=ms(cost["wave"]), talk_ms=ms(cost["talk"]),
                   fifth_wave_ms=cost["wave"][4], graphs=graph_count(cost["graphs"]),
                   step_ms=ms(f["total_ms"] for f in frames))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fixtures", type=Path, required=True)
    p.add_argument("--require-graphs", action="store_true")
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("prefix", type=Path, nargs="+")
    args = p.parse_args()
    for prefix in args.prefix:
        for row in summarize(prefix, args.fixtures, args.repeats):
            if args.require_graphs and row["graphs"] is None:
                raise ValueError(f"{prefix} missing graph counters")
            print(json.dumps(row, separators=(",", ":"), allow_nan=False))
