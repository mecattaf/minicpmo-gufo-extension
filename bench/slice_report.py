#!/usr/bin/env python3
"""Verify one paced 1080p replay and one unpaced screen question on a fresh server.

Run the moving case first. Keep both WAVs and the single MCPMO_PROFILE_UNITS=1
server log. The screen transcript is reported verbatim, including wrong answers.
"""
import argparse
import json
from pathlib import Path

from receipts import record
from video_report import analyze, check_fixture, check_profile, sessions


def verify(prefix, cap, scenes, mixed):
    with Path(f"{prefix}.log").open() as log:
        moving, still = sessions(log)
    video_path = Path(f"{prefix}-moving/video-1080-1.json")
    screen_path = Path(f"{prefix}-still/screen.json")
    video = json.loads(video_path.read_text())
    screen = json.loads(screen_path.read_text())
    for path, data in ((video_path, video), (screen_path, screen)):
        if not path.with_suffix(".wav").is_file():
            raise ValueError(f"{path} missing WAV")
        for key in ("image_default_slices", "image_max_slices"):
            value = data["duplex"].get(key)
            if type(value) is not int or value != cap:
                raise ValueError(f"{path} expected {key}={cap}")
        if any("text_sha256" in u or u.get("interrupt") or "image_max_slices" in u
               for u in data["units"]):
            raise ValueError(f"{path} unexpected text, interruption or per-picture override")
    if any(video[k] != screen[k] for k in ("provider", "model", "duplex", "session_update_sha256")):
        raise ValueError("provider, model, capabilities or session policy changed between runs")

    row = analyze("video-1080-1", video_path, moving, scenes, cap)
    r = record(screen_path)
    if (r["case"] != "screen" or r["paced"] or r["mode"] != "audio" or
            r["images"] != [[3, "accepted"]] or r.get("cancelled_units") or screen.get("calls")):
        raise ValueError("expected an unpaced screen replay with only the third frame accepted")
    check_fixture(mixed, "screen", screen, 1080)
    for frame, unit in zip(still, screen["units"], strict=True):
        check_profile(screen_path, frame, unit)
        applied = unit["processed"].get("image_max_slices")
        if type(applied) is not int or applied != (cap if unit["seq"] == 3 else 0):
            raise ValueError(f"screen unit {unit['seq']} has an unexpected slice receipt")
    picture = still[2]
    if (not 1 <= picture["chunks"] <= cap + 1 or picture["visual_tokens"] <= 0 or
            row["chunks"] != [picture["chunks"]] or row["visual_per_frame"] != [picture["visual_tokens"]]):
        raise ValueError("visual chunks or tokens differ between the moving and still pictures")
    row["slice_cap"] = cap
    row["screen"] = {k: r[k] for k in ("input_sha256", "output_sha256", "text", "units", "paced", "samples")}
    row["screen"]["image_sha256"] = screen["units"][2]["image_sha256"]
    return row


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("prefix", type=Path)
    p.add_argument("--cap", type=int, required=True, choices=range(1, 10))
    p.add_argument("--scenes", type=Path, required=True)
    p.add_argument("--mixed", type=Path, required=True)
    args = p.parse_args()
    print(json.dumps(verify(args.prefix, args.cap, args.scenes, args.mixed),
                     separators=(",", ":"), allow_nan=False))
