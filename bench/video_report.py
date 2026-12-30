#!/usr/bin/env python3
"""Pair MCPMO_PROFILE_UNITS=1 server counters with one video_sweep.py socket run."""
import argparse
import json
from pathlib import Path
import re

from receipts import ms, record


CASES = ("video-base video-360-1 video-540-1 video-720-1 video-1080-1 "
         "video-1080-2 video-1080-4 video-720-2 video-720-4").split()
MODES = {"video": CASES, "reverse": CASES[::-1], "low": ["video-540-1", "video-1080-1"]}
VISUAL = re.compile(r"packed image encoded in\s+([\d.]+) ms by vision \((\d+) chunks, (\d+) total tokens")
UNIT = re.compile(r"\[mcpmo-unit\] (seq=\d+ .*?total_ms=[\d.]+)")


def sessions(lines):
    block, visual = [], None
    for line in lines:
        if found := VISUAL.search(line):
            if visual:
                raise ValueError("two vision results for a single unit")
            visual = dict(encoder_ms=float(found[1]), chunks=int(found[2]), visual_tokens=int(found[3]))
        if found := UNIT.search(line):
            frame = dict(v.split("=", 1) for v in found[1].split())
            seq = int(frame["seq"])
            if seq == 1 and block:
                yield block
                block = []
            if seq != len(block) + 1 or (frame["image_status"] == "accepted") != bool(visual):
                raise ValueError(f"profile discontinuity or missing visual tokens at {seq}")
            for key, value in list(frame.items()):
                if key.endswith("_ms"):
                    frame[key] = float(value)
                if key.endswith("_tokens") or key == "seq":
                    frame[key] = int(value)
            if visual:
                frame.update(visual)
                visual = None
            block.append(frame)
    if visual:
        raise ValueError("missing final profile")
    if block:
        yield block


def rate(tokens, elapsed):
    return round(1000*tokens/elapsed, 2) if elapsed else None


def analyze(name, path, frames):
    data = json.loads(path.read_text())
    r = record(path)
    if name != r["case"] or not r["paced"] or r["units"] != 16 or len(frames) != 16:
        raise ValueError(f"{path} expected 16 paced units")
    height, stride = (0, 0) if name == "video-base" else map(int, name.split("-")[1:])
    targets = list(range(1, 17, stride)) if stride else []
    if r["images"] != [[i, "accepted"] for i in targets]:
        raise ValueError("expected every scheduled frame to be accepted")
    hashes = []
    for frame, unit in zip(frames, data["units"], strict=True):
        if any(frame[key] != unit["processed"][key] for key in ("seq", "decision", "image_status")):
            raise ValueError(f"{path} profile does not match server receipt")
        if "image_sha256" in unit:
            hashes.append(unit["image_sha256"])
    if len(set(hashes)) != len(targets):
        raise ValueError("expected unique frames")
    v = [f for f in frames if "visual_tokens" in f]
    gen = sum(f["generated_tokens"] for f in frames)
    dec = sum(f["decode_ms"] for f in frames)
    pref = sum(f["prefill_tokens"] for f in frames)
    p_ms = sum(f["prefill_ms"] for f in frames)
    if not gen or not dec or not pref or not p_ms:
        raise ValueError(f"{path} missing evaluation counters")
    visual = sum(f["visual_tokens"] for f in v)
    total = sum(f["total_ms"] for f in frames)
    result = {k: r.get(k) for k in ("case", "provider", "model", "input_sha256", "session_update_sha256",
              "output_sha256", "units", "samples", "text", "context", "elapsed_s", "send_lag_ms",
              "late_units", "last_lag_ms", "end_lag_ms", "first_text_s", "first_signal_s",
              "joins", "within_turn_ms")}
    result.update(width=height*16//9, height=height, fps=len(v)/len(frames),
                  visual_per_frame=sorted({f["visual_tokens"] for f in v}),
                  chunks=sorted({f["chunks"] for f in v}), visual_per_s=visual/len(frames),
                  encode_ms=ms(f["encoder_ms"] for f in v), picture_step_ms=ms(f["total_ms"] for f in v),
                  prefill_tokens=pref, prefill_ms=round(p_ms, 3), prefill_tps=rate(pref, p_ms),
                  decode_tokens=gen, decode_ms=round(dec, 3), decode_tps=rate(gen, dec),
                  mean_step_ms=round(total/len(frames), 2), over_budget=sum(f["total_ms"]>1000 for f in frames),
                  context_per_s=round((r["context"][2]-r["context"][0]) / (len(frames)-1), 2),
                  caller_end_s=round(max(u.get("caller_end_s", 0) for u in data["units"]), 4))
    if r.get("first_signal_s") is not None:
        result["gap_ms"] = round(1000*(r["first_signal_s"]-result["caller_end_s"]), 1)
    return result


def compare(directory, logfile, order):
    with logfile.open() as f:
        rows = [analyze(name, directory/f"{name}.json", block)
                for name, block in zip(MODES[order], sessions(f), strict=True)]
    if len({(r["model"], r["input_sha256"], r["session_update_sha256"]) for r in rows}) != 1:
        raise ValueError("model, microphone or session changed")
    for row in rows:
        row["slice_cap"] = 1 if order == "low" else 6
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("log", type=Path)
    p.add_argument("--order", default="video", choices=list(MODES))
    args = p.parse_args()
    for row in compare(args.directory, args.log, args.order):
        print(json.dumps(row, separators=(",", ":"), allow_nan=False))
