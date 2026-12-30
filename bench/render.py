#!/usr/bin/env python3
"""Replay PCM on a shared clock, with the caller left and the model right."""
from array import array
import argparse
import hashlib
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


def buffered(chunks, output, buffer_ms):
    """Feed the example client's queue at 20 ms intervals, using captured arrivals."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
    from talk import Audio, SILENCE

    audio = Audio(buffer_ms)
    speech = array("h")
    pos = index = frame = 0
    while index < len(chunks) or audio.pending:
        while index < len(chunks) and chunks[index]["arrival_s"] <= frame / 50:
            n = chunks[index]["samples"]
            audio.append(output[pos:pos+n].tobytes())
            pos += n
            index += 1
        speech.frombytes(audio.tick(SILENCE)[1])
        frame += 1
    return speech


def immediate(chunks, output):
    speech = array("h")
    pos = 0
    for chunk in chunks:
        start = round(chunk["arrival_s"] * RATE)
        if start > len(speech):
            speech.extend(array("h", [0]) * (start - len(speech)))
        n = chunk["samples"]
        speech.extend(output[pos:pos+n])
        pos += n
    return speech


def render(args):
    timing = json.loads(Path(args.timeline).read_text())
    caller = array("h", [0]) * (timing["lead_ms"] * 24)
    caller.extend(load(args.caller))
    output = load(args.reply)
    chunks = timing["chunks"]
    if sum(c["samples"] for c in chunks) != len(output):
        raise ValueError("Timeline and model audio length differ")
    for role, samples in (("input", caller), ("output", output)):
        expected = timing.get(role + "_sha256")
        if expected and hashlib.sha256(samples).hexdigest() != expected:
            raise ValueError(f"{role} samples differ from this timeline")
    reserve = getattr(args, "buffer_ms", None)
    if getattr(args, "adaptive_buffer", False):
        from playout import replay
        _, speech = replay(timing, output, adaptive=True)
    else:
        speech = immediate(chunks, output) if reserve is None else buffered(chunks, output, reserve)
    write_stereo(args.output, caller, speech)


def write_stereo(path, caller, speech):
    """Mix the caller toward the left and the assistant toward the right."""
    if sys.byteorder != "little":
        raise RuntimeError("PCM renderer requires a little-endian host")
    length = max(len(caller), len(speech))
    caller.extend(array("h", [0]) * (length - len(caller)))
    speech.extend(array("h", [0]) * (length - len(speech)))
    stereo = array("h")
    for a, b in zip(caller, speech):
        stereo.append(round((4 * a + b) / 5))
        stereo.append(round((a + 4 * b) / 5))
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(stereo.tobytes())


if __name__ == "__main__":
    if sys.byteorder != "little":
        raise RuntimeError("PCM renderer requires a little-endian host")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("caller", "reply", "timeline", "output"):
        p.add_argument("--" + name, required=True)
    reserve = p.add_mutually_exclusive_group()
    reserve.add_argument("--buffer-ms", type=int, help="simulate the 20 ms client with this reserve (0 to 500 ms)")
    reserve.add_argument("--adaptive-buffer", action="store_true", help="use talk.py with paced socket_replay unit receipts")
    args = p.parse_args()
    if args.buffer_ms is not None and not 0 <= args.buffer_ms <= 500:
        p.error("--buffer-ms must be 0 to 500")
    render(args)
