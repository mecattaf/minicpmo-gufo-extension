#!/usr/bin/env python3
"""Prepare three matched 454-second prefixes of a mixed.py walk fixture."""
import argparse
import json
from pathlib import Path
import shutil

SECOND = 24000 * 2
UNITS = 454
GUIDE = "Answer the new math question only."
CASES = ("walk-control", "walk-cut", "walk-guide")


def generate(walk, output):
    source = walk / "input.s16le"
    plan = json.loads((walk / "plan.json").read_text())
    if not isinstance(plan, list) or len(plan) < UNITS or source.stat().st_size != len(plan) * SECOND:
        raise ValueError("expected at least 454 complete one-second PCM16 units")
    plan = plan[:UNITS]
    if any({"listen", "interrupt", "text"} & unit.keys() for unit in plan[436:439]):
        raise ValueError("expected the original unmodified correction at units 437–439")
    with source.open("rb") as f:
        pcm = f.read(UNITS * SECOND)
    if any((output / name).exists() for name in CASES):
        raise FileExistsError("choose a fresh output directory for the correction cases")
    if output.resolve() != walk.parent.resolve():
        # Preserve the original ../assets/ paths. socket_replay requires each
        # referenced picture to be inside its fixture tree.
        assets = (walk.parent / "assets").resolve()
        files = {(walk / step["image"]).resolve() for step in plan if "image" in step}
        output.mkdir(parents=True)
        for path in files:
            target = output / "assets" / path.relative_to(assets)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        policy = walk.parent / "speech.json"
        if policy.exists():
            shutil.copyfile(policy, output / policy.name)
    for name in CASES:
        steps = plan.copy()
        if name != "walk-control":
            steps[436] = dict(steps[436], listen=True, interrupt=True)
            steps[437] = dict(steps[437], listen=True)
        if name == "walk-guide":
            steps[438] = dict(steps[438], text=GUIDE)
        case = output / name
        case.mkdir()
        (case / "plan.json").write_text(json.dumps(steps, indent=2) + "\n")
        (case / "input.s16le").write_bytes(pcm)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("walk", type=Path, help="walk directory containing plan.json and input.s16le")
    parser.add_argument("output", type=Path, help="new fixture root or the existing walk parent directory")
    args = parser.parse_args()
    generate(args.walk, args.output)
