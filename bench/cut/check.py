#!/usr/bin/env python3
"""Compare full native host/device replays. Use a fresh directory per pair."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess

SNAP = re.compile(r"reply snapshot device=(\d+) bytes=(\d+) host=(\d+) ms=([\d.]+)")


def read(path):
    rows = []
    with path.open("rb") as f:
        while header := f.readline():
            fields = tuple(map(int, header.split()))
            if len(fields) != 12:
                raise ValueError(f"{path}: invalid trace header")
            size, samples = fields[-2:]
            text, pcm = f.read(size), f.read(4 * samples)
            if len(text) != size or len(pcm) != 4 * samples:
                raise ValueError(f"{path}: truncated unit")
            rows.append((fields, text, pcm))
    return rows


def check(root):
    pairs = []
    for mode, name in enumerate(("host", "device")):
        log = (root / f"{name}.log").read_text(errors="replace")
        snapshots = SNAP.findall(log)
        if len(snapshots) < 4 or any(int(d) != mode or not 0 < int(h) <= int(b)
                                     or (int(h) < int(b)) != bool(mode) for d, b, h, _ in snapshots):
            raise ValueError(f"{name}: wrong capture path, fallback or missing snapshot")
        print(name, "snapshot ms", [float(s[3]) for s in snapshots])
        pairs.append(read(root / f"{name}.bin"))
    host, device = pairs
    if not host or len(host) != len(device):
        raise ValueError("different unit counts or empty trace")
    for a, b in zip(host, device):
        if a != b:
            changed = [key for key, x, y in zip(("metadata", "text", "PCM"), a, b) if x != y]
            raise ValueError(f"cut={a[0][0]} seq={a[0][1]} differs in {changed}")
    print(len(host), "identical units, SHA256", hashlib.sha256((root / "host.bin").read_bytes()).hexdigest())
    for cut in (1, 0):
        rows = [r for r in host if r[0][0] == cut]
        if len(rows) < 18:
            raise ValueError("incomplete replay")
        answer = b"".join(row[1] for row in rows[-8:]).decode()
        match = bool(re.search(r"\b(?:4|four)\b", answer, re.I))
        print("rollback" if cut else "listen", "mentions four", match, repr(answer))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--run", nargs=3, metavar=("PROBE", "MODEL", "VOICE"))
    args = p.parse_args()
    if args.run:
        args.out.mkdir(parents=True, exist_ok=False)
        for mode, name in enumerate(("host", "device")):
            with (args.out / f"{name}.log").open("xb") as log:
                subprocess.run([*args.run, args.out / f"{name}.bin"], check=True,
                               stdout=log, stderr=subprocess.STDOUT,
                               env=dict(os.environ, MCPMO_DEVICE_SNAPSHOT=str(mode)))
    check(args.out)
