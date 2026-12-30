#!/usr/bin/env python3
"""Measure exposed latency outside the native unit timer on a verified video replay.

Run after the sweep in VIDEO.md. All distributions give sample count and
[median, nearest-rank p95, maximum] in milliseconds, or null if empty.
"""
import argparse
import json
import math
from pathlib import Path

from receipts import ms
import video_report


def measure(data, frames):
    """Use client monotonic stamps and native durations. No shared clock needed."""
    arrivals = {}
    for chunk in data["chunks"]:
        seq = chunk["seq"]
        # This provider sends one complete PCM block per output unit.
        if seq in arrivals or not 1 <= seq <= len(frames):
            raise ValueError(f"unexpected audio block at unit {seq}")
        arrivals[seq] = chunk

    previous = predicted = 0
    rows = []
    for unit, frame in zip(data["units"], frames, strict=True):
        seq = unit["seq"]
        reply = unit.get("reply", {})
        sent = 1000 * unit["sent_s"]
        processed = 1000 * unit["processed_s"]
        finish = 1000 * reply.get("done_s", unit["processed_s"])
        # The receipt may precede speech synthesis. The profile covers it.
        native = frame["total_ms"]
        early = unit["processed"]["total_ms"]
        if (not all(map(math.isfinite, (sent, processed, finish, native, early))) or
                not max(previous, sent) <= processed <= finish or
                not 0 <= early <= native + .001 or native <= 0):
            raise ValueError(f"invalid unit timing at {seq}")
        predicted = max(predicted, sent) + native
        row = dict(native=native, finish=finish, predicted=predicted)
        if sent >= previous:
            row.update(elapsed=finish-sent, residual=finish-sent-native)
        if frame["decision"] == "speak":
            row["pending"] = native - early
        if "first_text_s" in reply:
            first = 1000 * reply["first_text_s"]
            if not processed <= first <= finish:
                raise ValueError(f"invalid first text time at {seq}")
            row["text"] = first - processed
        chunk = arrivals.get(seq)
        if (chunk is not None and chunk["samples"] != reply.get("samples")) or (
                chunk is None and reply.get("samples", 0)):
            raise ValueError(f"PCM count mismatch at {seq}")
        if chunk:
            arrival = 1000 * chunk["arrival_s"]
            if not processed <= arrival <= finish:
                raise ValueError(f"invalid PCM time at {seq}")
            row["tail"] = finish - arrival
            if sent >= previous:
                row["pcm"] = arrival - sent - native
        rows.append(row)
        previous = finish
    return rows


def summary(rows):
    def distribution(key):
        values = [row[key] for row in rows if key in row]
        return dict(n=len(values), ms=ms(values))

    elapsed = sum(row.get("elapsed", 0) for row in rows)
    residual = sum(row.get("residual", 0) for row in rows)
    return dict(units=len(rows), unqueued_completion_residual=distribution("residual"),
                unqueued_pcm_residual=distribution("pcm"),
                unqueued_residual_percent=round(100*residual/elapsed, 3) if elapsed else None,
                processed_to_text=distribution("text"), pcm_to_done=distribution("tail"),
                native_after_receipt_timer=distribution("pending"))


def report(directory, log, order, fixtures=None):
    verified = video_report.compare(directory, log, order, fixtures)
    cases, all_rows = [], []
    with log.open() as stream:
        for case, frames in zip(verified, video_report.sessions(stream), strict=True):
            path = directory / (case["case"] + ".json")
            rows = measure(json.loads(path.read_text()), frames)
            all_rows.extend(rows)
            last = rows[-1]
            cases.append(dict(case=case["case"], mean_native_ms=case["mean_step_ms"],
                              unqueued=sum("residual" in row for row in rows),
                              end_lag_ms=round(last["finish"] - 1000*len(rows), 2),
                              prediction_error_ms=round(last["finish"] - last["predicted"], 2)))
    first = verified[0]
    return dict(model=first["model"], input_sha256=first["input_sha256"],
                session_update_sha256=first["session_update_sha256"],
                fixture_verified=first["fixture_verified"], slice_cap=first["slice_cap"],
                cases=cases, **summary(all_rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("log", type=Path)
    parser.add_argument("--order", default="video", choices=list(video_report.MODES))
    parser.add_argument("--fixtures", type=Path, help="video_sweep.py output directory")
    args = parser.parse_args()
    print(json.dumps(report(args.directory, args.log, args.order, args.fixtures), indent=2, allow_nan=False))
