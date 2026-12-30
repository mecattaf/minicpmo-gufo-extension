#!/usr/bin/env python3
"""Compare matching input recordings. Do not rank behavior from latency alone."""
import argparse
import json
from pathlib import Path
from statistics import median


def collect(directory):
    cases = {}
    for path in directory.glob("*.json"):
        r = json.loads(path.read_text())
        if "chunks" in r:
            cases[path.stem] = r
    return cases


def dialog(r):
    # The first gap of a multi-part recording is relative to the *last*
    # caller syllable. Inspect the individual utterances on one clock.
    offset = 0
    events = []
    for row in r["responses"]:
        delta = row["transcript"][offset:]
        offset += len(delta)
        if delta:
            events.append(f'{row["done_s"]:.2f} {delta.strip()}')
    return " / ".join(events)


def compare(left, right):
    if left["input_sha256"] != right["input_sha256"]:
        raise ValueError("input PCM mismatch")
    if left["lead_ms"] != right["lead_ms"]:
        raise ValueError("lead mismatch")
    if abs(left["caller_last_active_s"] - right["caller_last_active_s"]) > 1/24000:
        raise ValueError("caller activity mismatch")
    return left["gap_ms"], right["gap_ms"]


def report(a, b):
    common = sorted(a.keys() & b.keys())
    if not common:
        raise ValueError("no matching recordings")
    if a.keys() != b.keys():
        print("Unpaired cases", *sorted(a.keys() ^ b.keys()))
    counts = []
    for name in common:
        left, right = a[name], b[name]
        pair = compare(left, right)
        if name == "cut" or name.startswith("count-"):
            print(name, "unit text by delivery time in seconds")
            print("  A", dialog(left))
            print("  B", dialog(right))
        else:
            if name in {"count0", "count250", "count500", "count750"}:
                counts.append(pair)
            print(name, "first sound in ms", *pair, "longest empty queue in ms",
                  left["max_starved_ms"], right["max_starved_ms"],
                  "PCM", "same" if left["output_sha256"] == right["output_sha256"] else "different")
    if len(counts) == 4:
        print("Count medians in ms", *(round(median(col), 2) for col in zip(*counts)),
              "paired median B minus A", round(median(y-x for x, y in counts), 2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("a", type=Path)
    p.add_argument("b", type=Path)
    args = p.parse_args()
    report(collect(args.a), collect(args.b))
