#!/usr/bin/env python3
"""Replay paced WebSocket arrivals through the example player without any devices."""
import argparse
from array import array
import json
from pathlib import Path
from statistics import mean, median
import sys

from render import buffered, load
from socket_report import check_wav
from timeline import bounds

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from talk import Conversation, RATE, SILENCE


def replay(trace, pcm, *, fixed=0, adaptive=False):
    """Keep the original arrival clock. No caller-driven flush in any arm."""
    if not (trace.get("completed") and trace.get("paced") and trace.get("units")
            and trace.get("mode") == "audio"):
        raise ValueError("use a complete paced socket_replay audio trace with unit receipts")
    client = Conversation(buffer_ms=fixed, adaptive_buffer=adaptive)
    played = array("h")
    first, gaps = {}, []
    chunks = iter(trace["chunks"])
    chunk = next(chunks, None)
    pos = end = 0
    previous = None

    def advance(stamp):
        while len(played) / RATE < stamp:
            if played:
                client.before_packet()
            played.frombytes(client.tick(SILENCE)[1])

    for row in trace["units"]:
        unit = row["processed"]
        advance(row["processed_s"])
        client.processed(unit)
        if unit["listen_only"]:
            previous = None
        while chunk and chunk["seq"] == row["seq"]:
            advance(chunk["arrival_s"])
            n = chunk["samples"]
            part = pcm[pos:pos+n].tobytes()
            client.append(part)
            # The next player tick plus all queued samples preceding this
            # chunk includes any padding actually added by the client.
            start = len(played) + len(client.pending)//2 - n
            turn = unit["turn_id"]
            if previous == turn and start > end:
                gaps.append([row["seq"], start-end])
            if turn not in first and (active := bounds(part)):
                first[turn] = start + round(active[0]*RATE)
            previous, end = turn, start+n
            pos += n
            chunk = next(chunks, None)
    if chunk or pos != len(pcm):
        raise ValueError("unmatched PCM or out-of-order audio")
    while client.pending:
        played.frombytes(client.tick(SILENCE)[1])
    if not adaptive:
        reference = buffered(trace["chunks"], pcm, fixed)
        if played[:len(reference)] != reference or any(played[len(reference):]):
            raise ValueError("fixed player and reference renderer disagree")
    return dict(first_samples=list(first.values()), gaps=gaps), played


def measure(path):
    trace = json.loads(path.read_text())
    if not trace.get("units") or not trace["units"][-1].get("processed"):
        raise ValueError(f"{path} requires a socket replay with timed unit receipts")
    wav = path.with_suffix(".wav")
    check_wav(trace, wav)
    pcm = load(str(wav))
    result = {k: trace[k] for k in ("model", "case", "input_sha256", "output_sha256")}
    result["turn_open_at_end"] = bool(trace["units"][-1]["processed"]["turn_id"]
                                       and not trace["units"][-1]["processed"]["turn_end"])
    for name, options in (("zero", {}), ("fixed150", dict(fixed=150)), ("adaptive", dict(adaptive=True))):
        result[name], _ = replay(trace, pcm, **options)
    return result


def summary(rows, arm):
    extra, later, gaps = [], [], []
    for row in rows:
        starts = zip(row[arm]["first_samples"], row["zero"]["first_samples"], strict=True)
        delays = [(a-b) / 24 for a, b in starts]
        extra.extend(delays)
        later.extend(delays[1:])
        gaps.extend(samples / 24 for _, samples in row[arm]["gaps"])
    return dict(turns=len(extra), gaps=len(gaps), total_gap_ms=sum(gaps),
                longest_gap_ms=max(gaps, default=0),
                mean_added_ms=round(mean(extra), 1) if extra else None,
                median_added_ms=median(extra) if extra else None,
                later_median_added_ms=median(later) if later else None)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--traces", type=Path, nargs="+", help="paced JSON traces with matching WAVs")
    source.add_argument("--report", type=Path, help="summarize previously measured JSONL")
    p.add_argument("--save", type=Path, help="save per-recording sample offsets to a new JSONL")
    args = p.parse_args()
    if args.report:
        rows = [json.loads(line) for line in args.report.read_text().splitlines()]
    else:
        rows = [measure(path) for path in args.traces]
    if args.save:
        with args.save.open("x") as f:
            for row in rows:
                print(json.dumps(row, separators=(",", ":")), file=f)
    for model in sorted({r["model"] for r in rows}) + ["combined"]:
        group = [r for r in rows if model in (r["model"], "combined")]
        for arm in ("zero", "fixed150", "adaptive"):
            print(model, arm, json.dumps(summary(group, arm)))
