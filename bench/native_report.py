#!/usr/bin/env python3
"""Verify the mixed.cpp adapter replays and export one row per case."""
from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path
from statistics import median

from timeline import Playback, bounds


def row(case, paced, text_only):
    raw = (case / "input.s16le").read_bytes()
    reply = (case / "output.s16le").read_bytes()
    plan = json.loads((case / "plan.json").read_text())
    units = list(map(json.loads, (case / "units.jsonl").read_text().splitlines()))
    if len(units) != len(plan) or len(raw) != 48000 * len(plan):
        raise ValueError(f"{case} incomplete input")
    pcm_offset = 0
    player = Playback()
    spoken = []
    statuses = []
    for i, (step, u) in enumerate(zip(plan, units, strict=True), 1):
        if (u["seq"], u["frame_id"], u["start_sample"], u["end_sample"]) != (i, i, 24000*(i-1), 24000*i):
            raise ValueError(f"{case} sample clock at {i}")
        if (u["listen_only"] != step.get("listen", False) or
                u["text_bytes"] != len(step.get("text", "").encode())):
            raise ValueError(f"{case} annotation mismatch at {i}")
        if u["listen_only"] and (u["text"] or u["samples"] or u["speaking"]):
            raise ValueError(f"{case} output during quiet observation at {i}")
        if "image_seq" in step or u["image"] != "none":
            statuses.append([i, u["image"]])
        if u["text"]:
            spoken.append([i, u["text"]])
        if u["samples"]:
            size = 2*u["samples"]
            pcm = reply[pcm_offset:pcm_offset+size]
            if len(pcm) != size or text_only:
                raise ValueError(f"{case} unexpected PCM at {i}")
            if paced:
                player.append(u["complete_ms"]/1000, pcm)
            pcm_offset += size
    if pcm_offset != len(reply):
        raise ValueError(f"{case} extra PCM")
    summary = dict(case=case.name, paced=paced, text_only=text_only, units=len(units),
                   input_sha256=hashlib.sha256(raw).hexdigest(),
                   output_sha256=hashlib.sha256(reply).hexdigest(), samples=len(reply)//2,
                   quiet=sum(u["listen_only"] for u in units), images=statuses, text=spoken,
                   position_last=units[-1].get("position", units[-1]["context"]),
                   peak_process_kib=max(u["rss_peak_kib"] for u in units),
                   median_step_ms=round(median(u["unit_ms"] for u in units), 2),
                   max_step_ms=round(max(u["unit_ms"] for u in units), 2))
    if paced:
        summary["max_send_lag_ms"] = round(max(u["max_lag_ms"] for u in units), 2)
        first = next((c["sound_start_s"] for c in player.chunks if c["sound_start_s"] is not None), None)
        if first is not None:
            summary["first_signal_s"] = round(first, 4)
            if case.name not in ("repeat", "correction", "typed", "hold", "stop") and bounds(raw):
                summary["gap_ms"] = round(1000 * (first - bounds(raw)[1]), 2)
    return summary


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--paced", action="store_true")
    parser.add_argument("--text-only", action="store_true")
    args = parser.parse_args()
    for path in sorted(args.directory.glob("*/plan.json")):
        print(json.dumps(row(path.parent, args.paced, args.text_only), ensure_ascii=False))
