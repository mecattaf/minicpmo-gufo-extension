#!/usr/bin/env python3
"""Run the paced caller suite against one running Gufo WebSocket configuration."""
import argparse
import asyncio
from pathlib import Path

from realtime import replay
from phases import OFFSETS

# Each case opens a fresh conversation. Keep sending silence after the caller
# stops so both a late reply and an unsolicited restart can be observed.
CASES = {
    "math": ("math", 0, 9),
    "greeting": ("greeting", 0, 9),
    "france": ("france", 0, 9),
    "pause": ("pause", 0, 9),
    "planets": ("planets", 0, 20),
    **{f"count{lead}": ("caller24", lead, 11) for lead in (0, 250, 500, 750)},
    "cut": ("overlap24", 0, 12),
    **{f"count-{cue}": (f"count-{cue}", 0, 14)
       for cue in ("agree", "halt", "hold", "hold-go", "wait", "wait-continue")},
}


PHASES = {f"cut{i}": (f"cut{i}", 0, 12) for i in OFFSETS}


async def suite(args):
    args.output.mkdir(parents=True, exist_ok=False)
    for name in args.cases or CASES:
        stem, lead, tail = (CASES | PHASES)[name]
        print(name, flush=True)
        await replay(argparse.Namespace(
            url=args.url, lead_ms=lead, tail=tail,
            input=str(args.fixtures / f"{stem}.wav"),
            output=str(args.output / f"{name}.wav"),
            timeline=args.output / f"{name}.json"))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    p.add_argument("--fixtures", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--cases", choices=list(CASES | PHASES), nargs="+")
    asyncio.run(suite(p.parse_args()))
