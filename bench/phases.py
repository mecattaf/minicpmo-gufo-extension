#!/usr/bin/env python3
"""Move the caller's interruption within the assistant's reply, holding the first request fixed."""
import argparse
from pathlib import Path
import wave

OFFSETS = (0, 250, 500, 750)


def generate(path, target):
    with wave.open(str(path), "rb") as w:
        if w.getparams()[:3] != (1, 2, 24000):
            raise ValueError("use mono 24 kHz PCM16 overlap24.wav")
        data = w.readframes(w.getnframes())
    # Split in silence after the first caller and before the 8 s correction.
    pos = 7 * 48000
    if len(data) <= 8 * 48000 or any(data[pos-24000:pos+24000]):
        raise ValueError("expected a silent edit point at 7 seconds")
    target.mkdir(parents=True, exist_ok=True)
    for offset in OFFSETS:
        with wave.open(str(target / f"cut{offset}.wav"), "wb") as w:
            w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            w.writeframes(data[:pos] + bytes(48 * offset) + data[pos:])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    generate(args.input, args.output)
