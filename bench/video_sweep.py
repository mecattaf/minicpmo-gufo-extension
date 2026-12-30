#!/usr/bin/env python3
"""Vary still-image size and cadence over one synthetic 16-second socket replay.

Run video_sweep.py MIXED_FIXTURES NEW_ROOT after mixed.py. The last part of
each case name is the stride in seconds. Strides 1, 2 and 4 send 1, 0.5
and 0.25 pictures per second on the same continuous microphone timeline.
"""
import argparse
import json
from pathlib import Path
import shutil

from PIL import Image, ImageDraw, ImageFont


HEIGHTS = (360, 540, 720, 1080)
CASES = [(h, 1) for h in HEIGHTS] + [(h, n) for h in (1080, 720) for n in (2, 4)]
SECONDS = 16
SECOND = 24000 * 2


def desktop(screen, second):
    """Drag a synthetic graph window across the editor with the pointer."""
    frame = screen.copy()
    d = ImageDraw.Draw(frame)
    x = 340 + 70 * second
    y = 520 - 16 * min(second, 15-second)
    d.rounded_rectangle((x, y, x+460, y+250), 12, "#182b3c", "#8cbbdb", 3)
    d.text((x+22, y+14), "Sensor history", font=ImageFont.load_default(size=22), fill="white")
    for row in range(5):
        d.line((x+22, y+65+40*row, x+438, y+65+40*row), "#3c536c", 2)
    points = [(x+28+27*i, y+220-v) for i, v in enumerate(
        (16, 20, 56, 32, 60, 101, 48, 40, 67, 87, 62, 100, 145, 105, 117, 140))]
    d.line(points, "#65daca", 5)
    px, py = points[second]
    d.ellipse((px-10, py-10, px+10, py+10), "#ffba55")
    d.polygon([(x+240+dx, y+22+dy) for dx, dy in
               ((0, 0), (0, 48), (12, 36), (20, 54), (30, 50), (22, 32), (40, 32))],
              fill="white", outline="#101620", width=3)
    return frame


def generate(source, output):
    with (source / "count-normal/input.s16le").open("rb") as f:
        raw = f.read(SECONDS * SECOND)
    if len(raw) != SECONDS * SECOND:
        raise ValueError("count-normal requires at least 16 seconds of 24 kHz mono PCM16")
    pcm = raw[:7*SECOND].ljust(SECONDS * SECOND, b"\0")
    with Image.open(source / "assets/screen.png") as original:
        if original.size != (1920, 1080):
            raise ValueError("expected the 1920 × 1080 mixed.py desktop")
        screen = original.convert("RGB")
    output.mkdir(parents=True)
    shutil.copyfile(source / "speech.json", output / "speech.json")
    for h in HEIGHTS:
        (output / "assets" / str(h)).mkdir(parents=True)
    # Render once at full resolution. Lower cadences select a strict subset
    # of the same encoded frames, indexed by capture time, never by arrival.
    for t in range(SECONDS):
        frame = desktop(screen, t)
        for h in HEIGHTS:
            resized = frame.resize((16*h//9, h), Image.Resampling.LANCZOS)
            resized.save(output / "assets" / str(h) / f"{t}.png")
    for h, stride in [(0, 0), *CASES]:
        directory = output / (f"video-{h}-{stride}" if h else "video-base")
        directory.mkdir()
        plan = [{"listen": True} if t < 3 else {} for t in range(SECONDS)]
        if stride:
            for t in range(0, SECONDS, stride):
                plan[t].update(image=f"../assets/{h}/{t}.png", image_seq=t+1)
        (directory / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        (directory / "input.s16le").write_bytes(pcm)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="existing root generated with bench/mixed.py")
    parser.add_argument("output", type=Path, help="new fixture directory for bench/socket_replay.py")
    args = parser.parse_args()
    generate(args.source, args.output)
