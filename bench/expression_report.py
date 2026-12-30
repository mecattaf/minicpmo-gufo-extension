#!/usr/bin/env python3
"""Measure unchanged synthetic WAV samples from expression.py with Praat."""
import argparse
import hashlib
import json
from pathlib import Path
import wave

import numpy as np
import parselmouth

from expression import LINES, REQUESTS, WIDTH


def measure(pcm):
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768
    if not len(x):
        return {}
    # Use non-overlapping 10 ms RMS windows. Ignore leading and trailing quiet.
    rms = np.sqrt(np.mean(np.pad(x, (0, -len(x) % 240)).reshape(-1, 240)**2, axis=1))
    active = np.flatnonzero(rms >= 10**(-42/20))
    if not len(active):
        return {}
    sound = parselmouth.Sound(x, sampling_frequency=24000)
    pitch = sound.to_pitch(time_step=.01, pitch_floor=65, pitch_ceiling=450)
    hz = pitch.selected_array["frequency"]
    hz = hz[hz > 0]
    gaps = np.diff(active) - 1
    r = dict(active_span_ms=int(active[-1]-active[0]+1)*10,
             peak_gap_ms=int(gaps.max(initial=0))*10,
             pauses_ms=[int(g)*10 for g in gaps if g>=15],
             rms_dbfs=round(float(20*np.log10(np.sqrt(np.mean(rms[active]**2)))), 2))
    if len(hz) >= 10:
        r.update(f0_hz=[round(float(v), 1) for v in np.percentile(hz, [10, 50, 90])],
                 tail_hz=round(float(np.median(hz[-10:])), 1), voiced_frames=len(hz))
    return r


def review(path):
    data = json.loads(path.read_text())
    with wave.open(str(path.with_suffix(".wav")), "rb") as wav:
        if wav.getparams()[:3] != (1, 2, 24000):
            raise ValueError("unexpected PCM format")
        pcm = wav.readframes(wav.getnframes())
    units, blocks = data["units"], data["blocks"]
    if len(units) != len(blocks)*WIDTH or data["calls"]:
        raise ValueError("wrong unit count or unexpected tool")
    cursor = 0
    for i, block in enumerate(blocks):
        rows = units[i*WIDTH:(i+1)*WIDTH]
        utterance = "".join(u.get("reply", {}).get("text", "") for u in rows)
        samples = sum(u.get("reply", {}).get("samples", 0) for u in rows)
        raw = pcm[2*cursor:2*(cursor+samples)]
        if (block["text"] != utterance or block["start"] != cursor or samples != block["samples"]
                or hashlib.sha256(raw).hexdigest() != block["pcm_sha256"]
                or any(u["seq"] != j or u["processed"]["seq"] != j
                       for j,u in enumerate(rows, i*WIDTH+1))):
            raise ValueError("speech or sample discontinuity")
        cursor += samples
        exact = utterance.strip() == data["line"]
        if data["mode"] == "text" and samples:
            raise ValueError("text output leaked PCM")
        yield dict(model=data["model"], line=LINES.index(data["line"])+1, mode=data["mode"],
                   scope="turn" if data["local"] else "session", order=i+1,
                   condition=block["condition"], text=utterance, exact=exact,
                   turns=block["turns"], ends=block["ends"], start=block["start"],
                   samples=samples, pcm_sha256=block["pcm_sha256"], **measure(raw))
    if 2*cursor != len(pcm):
        raise ValueError("trailing PCM")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    expected = [f"{i}-{c}-audio.json" for i in (1, 2) for c in [*REQUESTS, "turn"]]
    expected += [f"{i}-turn-text.json" for i in (1, 2)]
    rows = [r for f in expected for r in review(folder/f)]
    if len(rows) != 34:
        raise ValueError("incomplete matrix")
    for row in rows:
        print(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
