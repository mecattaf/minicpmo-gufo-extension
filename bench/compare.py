#!/usr/bin/env python3
"""Compare the published Paris answer with its uninterrupted PCM on a shared gain."""
import argparse
from array import array
import json
from pathlib import Path
import wave

from render import load, RATE


def compare(q, reply):
    root = Path(__file__).parent
    sample = root / "samples" / f"duplex-q{q}.wav"
    report = json.loads((root / "results" / f"time{q}-interrupt.json").read_text())
    with wave.open(str(sample)) as f:
        assert f.getparams()[:3] == (2, 2, RATE)
        mix = array("h", f.readframes(f.getnframes()))
    raw = load(reply)
    # Both traces switch from counting to the correction at output unit 6.
    chunks = report["chunks"]
    assert report["responses"][5]["transcript"].lower().endswith("the capital")
    pos = sum(c["samples"] for c in chunks[:5])
    start = round(chunks[5]["arrival_s"] * RATE)
    assert start > 11.627 * RATE  # caller has finished
    end = start
    right = mix[1::2]
    joined = array("h")
    for chunk in chunks[5:8]:
        n = chunk["samples"]
        next_start = max(end, round(chunk["arrival_s"] * RATE))
        # Verify the exact stereo mix from the checked-in WAV against the
        # corresponding unbuffered response, including every silent sample.
        assert not any(mix[2*end:2*next_start])
        assert n == RATE
        assert mix[2*next_start:2*(next_start+n):2] == array("h", (round(x/5) for x in raw[pos:pos+n]))
        expected = array("h", (round(4*x/5) for x in raw[pos:pos+n]))
        assert right[next_start:next_start+n] == expected
        joined.extend(expected)
        pos += n
        end = next_start + n
    # Include the final consonant of Paris in Q4, which crosses chunk 3.
    extra = RATE // 5
    next_start = max(end, round(chunks[8]["arrival_s"] * RATE))
    assert not any(mix[2*end:2*next_start])
    expected = array("h", (round(4*x/5) for x in raw[pos:pos+extra]))
    assert right[next_start:next_start+extra] == expected
    joined.extend(expected)
    timed = right[start:next_start+extra]
    separated = timed + array("h", [0]) * (RATE * 3 // 4) + joined
    with wave.open(str(sample.with_name(f"france-q{q}.wav")), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(separated.tobytes())
    print(q, "timed excerpt starts in original at", start/RATE,
          "second excerpt starts at", len(timed)/RATE + .75)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("quant", choices=("4", "8"))
    p.add_argument("reply", help="uninterrupted assistant WAV from the original capture")
    args = p.parse_args()
    compare(args.quant, args.reply)
