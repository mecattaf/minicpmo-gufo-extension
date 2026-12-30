#!/usr/bin/env python3
"""Compare one video-base replay per server. Enable OMNI_PHASE_TRACE=1, OMNI_SPEECH_BENCH=A."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from statistics import median

from receipts import record


def profile(prefix):
    receipt = record(prefix.parent / (prefix.name + "-low") / "video-base.json")
    log = prefix.with_suffix(".log").read_text()
    ids = re.findall(r"\[speech\] unit=(\d+) count=(\d+) ids=([0-9a-f]+)", log)
    waves = re.findall(r"\[prof\] t2w .*?audio=1\.000s t2w_ms=([\d.]+) .*?final=0", log)
    phases = re.findall(r"\[phase\] .*?t2w .*?mel=([\d.]+) .*?voc=([\d.]+) .*?final=0 n=28\b", log)
    if (receipt["units"] != 16 or receipt["paced"] or not waves or not ids or
            len(waves) != len(phases) or len({u for u, _, _ in ids}) != len(ids)):
        raise ValueError(f"{prefix} use one full unpaced video-base run per profiled server")
    receipt.update(speech_id_trace=hashlib.sha256(json.dumps(ids).encode()).hexdigest(),
                   blocks=len(waves), median_wave_ms=median(map(float, waves)),
                   median_mel_ms=median(float(a) for a, _ in phases),
                   median_vocoder_ms=median(float(b) for _, b in phases))
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefixes", type=Path, nargs="+")
    rows = [profile(p) for p in parser.parse_args().prefixes]
    for row in rows:
        for key in ("model", "input_sha256", "session_update_sha256", "samples", "text",
                    "speech_id_trace", "blocks"):
            if row[key] != rows[0][key]:
                raise ValueError(f"{key} changed between runs")
        row["pcm_match"] = row["output_sha256"] == rows[0]["output_sha256"]
        print(json.dumps(row, separators=(",", ":"), allow_nan=False))
