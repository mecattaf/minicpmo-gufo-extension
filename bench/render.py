#!/usr/bin/env python3
"""Replay PCM on a shared clock, with the caller left and the model right."""
from array import array
import argparse
import json
from pathlib import Path
import sys
import wave

RATE = 24000


def load(path):
    with wave.open(path, 'rb') as f:
        if f.getparams()[:3] != (1, 2, RATE):
            raise ValueError(f"{path} must be 24 kHz mono PCM16")
        return array("h", f.readframes(f.getnframes()))


def render(args):
    timing = json.loads(Path(args.timeline).read_text())
    caller = array("h", [0]) * (timing["lead_ms"] * 24)
    caller.extend(load(args.caller))
    output = load(args.reply)
    speech = array("h")
    pos = 0
    for chunk in timing["chunks"]:
        start = round(chunk["arrival_s"] * RATE)
        if start > len(speech):
            speech.extend(array("h", [0]) * (start - len(speech)))
        n = chunk["samples"]
        speech.extend(output[pos:pos+n])
        pos += n
    if pos != len(output):
        raise ValueError("Timeline and model audio length differ")
    length = max(len(caller), len(speech))
    caller.extend(array("h", [0]) * (length - len(caller)))
    speech.extend(array("h", [0]) * (length - len(speech)))
    stereo = array("h")
    for a, b in zip(caller, speech):
        stereo.append(round((4 * a + b) / 5))
        stereo.append(round((a + 4 * b) / 5))
    with wave.open(args.output, "wb") as out:
        out.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(stereo.tobytes())


if __name__ == "__main__":
    if sys.byteorder != "little":
        raise RuntimeError("PCM renderer requires a little-endian host")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("caller", "reply", "timeline", "output"):
        p.add_argument("--" + name, required=True)
    render(p.parse_args())
