#!/usr/bin/env python3
"""Compare two synthetic Token2Wav runs. Pass file prefixes, e.g.

python3 bench/compare_flush.py runs/flushold4 runs/flushnew4

Each log must cover exactly the listed jobs in order. A profiler flush or
final marker denotes one expected duplex callback boundary, including silent
units. Only the completed socket receipt and PCM are externally observable.
Timings group audio units by pace and decision. t2w_ms sums native feeds for
the unit. step_ms is Gufo's total_ms at receipt, which can precede PCM.
client_ms runs from the last input packet to response.done or a lone receipt.
arrival_ms measures the first signal-bearing chunk from its unit's last packet.
Only paced runs report estimated FIFO signal time from the start of the clip.
The quiet tool replay records a PCM digest without a separate WAV.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

from receipts import ms, record


JOBS = {
    "snap": "typed left-circle right-square count-normal hold stop",
    "edge": "hold stop watch",
    "quietfast": "audio text",
    "cuts": "count-normal count-cut count-pause",
    "latency": "left-circle right-circle typed count-cut",
}
FEED = re.compile(r"\[prof\] t2w tok_in=(\d+) audio=([\d.]+)s t2w_ms=([\d.]+) rtf=[\d.]+ flush=([01]) final=([01])")


def sessions(log):
    """Keep sub-unit feeds with their boundary. Ignore empty startup sessions."""
    blocks = log.read_text().split("omni_duplex_session_end: session destroyed")
    if "[prof] t2w " in blocks[-1]:
        raise ValueError(f"{log} unfinished audio session")
    for block in blocks[:-1]:
        events = FEED.findall(block)
        if len(events) != block.count("[prof] t2w "):
            raise ValueError(f"{log} malformed profiler record")
        if not events:
            continue
        units, feeds = [], []
        for tokens, audio, elapsed, end, final in events:
            feeds.append((int(tokens), float(audio), float(elapsed), int(end), int(final)))
            if end == "1" or final == "1":
                units.append(feeds)
                feeds = []
        if feeds:
            raise ValueError(f"{log} unterminated Token2Wav unit")
        yield units


def onset(data, after=0):
    for c in data["chunks"]:
        if c["seq"] > after and c["sound_start_s"] is not None:
            sent = data["units"][c["seq"] - 1]["sent_s"]
            out = dict(seq=c["seq"], arrival_ms=round(1000 * (c["arrival_s"] - sent), 2))
            if data["paced"]:
                out["signal_s"] = round(c["sound_start_s"], 4)
            return out


def trace(path, profiles, timing):
    # record checks sample continuity, quiet constraints, WAV hashes and activity.
    r = record(path)
    data = json.loads(path.read_text())
    rows = data["units"]
    audio = r["mode"] == "audio"
    units = next(profiles, []) if audio else [[] for _ in rows]
    if len(units) != len(rows):
        raise ValueError(f"{path} expected {len(rows)} callback boundaries, got {len(units)}")
    identity = [r[k] for k in ("case", "model", "mode", "paced", "input_sha256", "session_update_sha256")]
    identity.append([[u.get(k) for k in ("text_sha256", "image_sha256", "image_seq", "capture_ms", "listen", "interrupt")]
                     for u in rows])
    check = dict(pcm=r["output_sha256"], images=r["images"], score=r.get("score"), rejections=r["rejections"],
                 calls=[(c["id"], c["seq"], c["name"], c["arguments"]) for c in data["calls"]],
                 chunks=[(c["seq"], c["samples"]) for c in data["chunks"]],
                 context=[], turns=[], responses=[], feeds=[])
    chunk_samples = defaultdict(int)
    for c in data["chunks"]:
        chunk_samples[c["seq"]] += c["samples"]
    for u, feeds in zip(rows, units, strict=True):
        m, reply = u["processed"], u.get("reply", {})
        check["context"].append(m["context_tokens"])
        check["turns"].append((m["frame_id"], m["decision"], m["turn_id"], m["turn_end"]))
        check["responses"].append((reply.get("samples"), reply.get("status"), reply.get("text")))
        check["feeds"].append([(n, t, end, final) for n, t, _, end, final in feeds])
        samples = sum(round(24000 * f[1]) for f in feeds)
        # The worker left-pads short non-final units outside tool mode.
        if samples and not feeds[-1][-1] and "tool" not in data:
            samples = max(samples, 24000)
        if samples != reply.get("samples", 0) or samples != chunk_samples[u["seq"]]:
            raise ValueError(f"{path} native and socket sample counts differ for unit {u['seq']}")
        if audio:
            pace = "paced" if r["paced"] else "fast"
            group = "forced" if u["listen"] else m["decision"]
            bucket = timing[f"{pace}_{group}"]
            bucket["t2w_ms"].append(sum(f[2] for f in feeds))
            bucket["step_ms"].append(m["total_ms"])
            done = reply.get("done_s", u["processed_s"])
            bucket["client_ms"].append(1000 * (done - u["sent_s"]))
    last_quiet = max((u["seq"] for u in rows if u["listen"]), default=0)
    summary = {k: r[k] for k in ("units", "samples", "context", "output_sha256", "textless_samples",
                                 "old_sound_after_hold_ms", "interrupt_processed_ms", "new_sound_ms",
                                 "first_signal_s", "gap_ms") if k in r}
    summary.update(callback_boundaries=len(units) if audio else 0, feeds=sum(map(len, units)),
                   empty_boundaries=sum(n == 0 and t == 0 and end == 1 and final == 0
                                        for feeds in units for n, t, _, end, final in feeds),
                   finals=sum(f[-1][-1] for f in units if f), chunks=len(data["chunks"]),
                   calls=len(data["calls"]), initial=onset(data))
    if last_quiet:
        summary.update(release_seq=last_quiet + 1, recovery=onset(data, last_quiet))
    if "score" in r:
        summary["recall"] = {k: r["score"][k] for k in ("resumed", "typed", "camera", "forecast")}
    return identity, check, summary


def compare(old, new, jobs):
    prefixes = (old, new)
    profiles = [sessions(Path(f"{p}.log")) for p in prefixes]
    timings = [defaultdict(lambda: defaultdict(list)) for _ in prefixes]
    pairs = []
    for job in jobs:
        names = JOBS[job].split()
        if job != "quietfast":
            for prefix in prefixes:
                root = Path(f"{prefix}-{job}")
                if {p.stem for p in root.glob("*.json")} != set(names):
                    raise ValueError(f"{root} missing or extra cases")
        for name in names:
            suffix = f"-{name}.json" if job == "quietfast" else f"/{name}.json"
            a, b = [trace(Path(f"{p}-{job}{suffix}"), log, stats)
                    for p, log, stats in zip(prefixes, profiles, timings, strict=True)]
            if a[0] != b[0]:
                raise ValueError(f"{job}/{name} mismatched inputs")
            changes = [k for k in a[1] if a[1][k] != b[1][k]]
            pairs.append(dict(case=f"{job}/{name}", mismatch=changes, stages=[a[2], b[2]]))
    if any(next(log, None) is not None for log in profiles):
        raise ValueError("unmatched audio sessions in logs")
    stats = [{group: dict(units=len(v["step_ms"]), **{k: ms(samples) for k, samples in v.items()})
              for group, v in timing.items()} for timing in timings]
    counts = ("units", "callback_boundaries", "feeds", "empty_boundaries", "finals", "chunks", "samples", "calls")
    totals = [{k: sum(p["stages"][i][k] for p in pairs) for k in counts} for i in range(2)]
    return dict(order=list(map(str, prefixes)), columns=["median", "p95", "max"],
                timing=stats, totals=totals, pairs=pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--jobs", nargs="+", choices=list(JOBS), default=list(JOBS))
    args = parser.parse_args()
    result = compare(args.baseline, args.candidate, args.jobs)
    print(json.dumps(result, indent=2, allow_nan=False))
    if any(p["mismatch"] for p in result["pairs"]):
        raise SystemExit("output changed, review before enabling")
