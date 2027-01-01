#!/usr/bin/env python3
"""Shorten run.py reports on stdin to one block per case."""
import json
import sys

for line in sys.stdin:
    r = json.loads(line)
    print(f"== {r['label']} {r['case']}: {'OK' if not r['wrong'] else r['wrong']}", flush=True)
    for at, kind, what in r["events"]:
        print(f"  {at:7.2f} {kind} {what}")
    for reply in r["replies"]:
        print(f"  reply {reply['created_s']}-{reply.get('done_s')} s {reply.get('status')} "
              f"{reply['audio_ms']} ms audio: {reply['text']!r}")
    for call in r["calls"]:
        print(f"  call {call}")
