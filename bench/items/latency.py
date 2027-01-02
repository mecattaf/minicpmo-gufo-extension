#!/usr/bin/env python3
"""Step times per case, from a serve.sh server log and its JSONL reports."""
import json
import re
from statistics import mean, median
import sys

UNIT = re.compile(r"\[mcpmo-unit\] seq=(\d+) decision=(\w+) image_status=(\w+) .*?generated_tokens=(\d+) "
                  r"decode_ms=([\d.]+) total_ms=([\d.]+)")
log, reports = sys.argv[1:]
sessions = []
for seq, decision, image, tokens, decode, total in UNIT.findall(open(log, errors="replace").read()):
    if seq == "1":
        sessions.append([])
    sessions[-1].append((decision, image, int(tokens), float(decode), float(total)))
cases = [json.loads(line) for line in open(reports)]
if len(cases) != len(sessions):
    raise SystemExit(f"{len(cases)} reports but {len(sessions)} conversations in the log")
print("| Case | Steps | Mean ms | Median ms | Max ms | Over 1 s | With a picture, mean ms | Decode tok/s |")
print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
for case, units in zip(cases, sessions):
    total = [u[4] for u in units]
    seen = [u[4] for u in units if u[1] == "accepted"]
    rate = 1000 * sum(u[2] for u in units) / max(sum(u[3] for u in units), 1e-9)
    print(f"| {case['case']} | {len(units)} | {mean(total):.0f} | {median(total):.0f} | {max(total):.0f} | "
          f"{sum(t > 1000 for t in total)} | {f'{mean(seen):.0f}' if seen else '–'} | {rate:.1f} |")
