#!/usr/bin/env python3
"""Measure old speech after caller onset with a FIFO and no playback cancellation.

The old utterance is annotated by its input boundaries in seconds, one per
returned PCM chunk. Use a provider trace, not an estimate from arrival times.
"""
import argparse
import json
from pathlib import Path


def measure(capture, onset, boundaries, rate=24000):
    chunks = capture["chunks"]
    n = len(boundaries)
    if not 0 < n < len(chunks) or boundaries != sorted(boundaries):
        raise ValueError("supply the old reply's ordered input times followed by a new reply")
    if not any(c["sound_start_s"] is not None and
               c["sound_start_s"] <= onset < c["sound_end_s"] for c in chunks[:n]):
        raise ValueError("cue missed active playback, review separately")
    end = 0
    hypothetical = None
    for boundary, chunk in zip(boundaries, chunks):
        arrival = chunk["arrival_s"]
        if arrival < boundary - .001:
            raise ValueError("input time after delivery")
        start = max(boundary, end)
        end = start + chunk["samples"] / rate
        if chunk["sound_end_s"] is not None:
            hypothetical = start + (chunk["sound_end_s"] - arrival - chunk["queue_s"])
    # A provider may flush a final buffer that contains only silence.
    i = max(i for i, c in enumerate(chunks[:n]) if c["sound_end_s"] is not None)
    last = chunks[i]
    first = next((c["sound_start_s"] for c in chunks[n:] if c["sound_start_s"] is not None), None)
    if first is None or first <= onset:
        raise ValueError("review silent or overlapping transitions manually")
    old_end = last["sound_end_s"]
    return dict(stop=old_end-onset, instant=hypothetical-onset, saving=old_end-hypothetical,
                final_input=boundaries[i]-onset, delivery=last["arrival_s"]-boundaries[i],
                remaining=old_end-last["arrival_s"], next_sound=first-capture["caller_last_active_s"])


def report(folder):
    for case in json.loads((folder / "boundaries.json").read_text()):
        capture = json.loads((folder / (case["name"] + ".json")).read_text())
        result = measure(capture, case["onset_s"], case["input_times_s"])
        print(case["name"], "ms", " ".join(f"{k}={round(v * 1000)}" for k, v in result.items()))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    report(p.parse_args().folder)
