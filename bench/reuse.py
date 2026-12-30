#!/usr/bin/env python3
"""Compare socket replays with and without consecutive frame reuse."""
import argparse
import json
from pathlib import Path
import re
from statistics import median

from socket_report import check_wav


def read_case(base, name):
    item = json.loads((base / f"{name}.json").read_text())
    if not item["completed"] or item["processed_count"] != 24:
        raise ValueError(f"{base}/{name}: incomplete replay")
    check_wav(item, base / f"{name}.wav")
    inputs = item["units"][:10]
    hits = []
    for i, unit in enumerate(inputs):
        if not unit["listen"] or unit["processed"]["image_status"] != "accepted":
            raise ValueError(f"missing silent image {i+1}")
        if i and unit["image_sha256"] == inputs[i-1]["image_sha256"]:
            hits.append(i)
    if hits != [i for i in range(1, 10) if name != "switch" or i != 5]:
        raise ValueError(f"wrong image sequence for {name}")
    delays = [inputs[i]["processed"]["total_ms"] for i in hits]
    text = "".join(u.get("reply", {}).get("text", "") for u in item["units"])
    signature = dict(model=item["model"], paced=item["paced"], input=item["input_sha256"],
                     images=[u["image_sha256"] for u in inputs], session=item["session_update_sha256"],
                     decisions=[u["processed"]["decision"] for u in item["units"]],
                     contexts=[u["processed"]["context_tokens"] for u in item["units"]],
                     text=text, samples=item["output_sha256"])
    return signature, delays


def compare(on, off):
    for name in ("still", "switch"):
        direct, a = read_case(on, name)
        baseline, b = read_case(off, name)
        changed = [key for key, value in direct.items() if baseline[key] != value]
        if changed:
            raise ValueError(f"{name} mismatched {changed}")
        yield dict(case=name, model=direct["model"], text=direct["text"], sha256=direct["samples"],
                   eligible=len(a), reuse_ms=[round(v, 2) for v in a], baseline_ms=[round(v, 2) for v in b],
                   median_reuse_ms=round(median(a), 2), median_baseline_ms=round(median(b), 2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("on", type=Path)
    p.add_argument("off", type=Path)
    p.add_argument("--on-log", type=Path)
    p.add_argument("--off-log", type=Path)
    args = p.parse_args()
    reports = list(compare(args.on, args.off))
    for path, target in [(args.on_log, 17), (args.off_log, 0)]:
        if path:
            actual = len(re.findall(r"\[prof\] identical image index=", path.read_text()))
            if actual != target:
                raise ValueError(f"{path}: expected {target} cache hits, got {actual}")
    print(json.dumps(reports, indent=2))
