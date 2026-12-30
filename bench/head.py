#!/usr/bin/env python3
"""Measure a scalar/vector pair in fresh Gufo processes on the same recorded input."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import wave

# Alternate the order within each quant. File replay runs as fast as possible.
ORDER = "4s 4v 4v 4s 8v 8s 4s 4v 4v 4s 8s 8v".split()
DECODER = {"4": "Q4_K_M", "8": "Q8_0"}


def measure(prefix, q, variant):
    rows = [json.loads(line) for line in prefix.with_suffix(".jsonl").read_text().splitlines()]
    result = json.loads(prefix.with_suffix(".json").read_text())
    log = prefix.with_suffix(".log").read_text()
    speech = [row for row in rows if row["is_speak"]]
    talker = [float(ms) for ms in re.findall(r"\[prof\] tts .*?talker_ms=([0-9.]+)", log)]
    with wave.open(str(prefix.with_suffix(".wav")), "rb") as wav:
        if wav.getparams()[:3] != (1, 2, 24000):
            raise ValueError(f"{prefix} unexpected audio format")
        pcm = wav.readframes(wav.getnframes())
    if (not speech or not speech[-1]["final"] or len(talker) != len(speech)
            or len(rows) != result["units"] or not pcm
            or sum(r["pcm_samples"] for r in rows) != len(pcm) // 2
            or result["pcm_samples"] != len(pcm) // 2):
        raise ValueError(f"{prefix} incomplete capture")
    return dict(quant=DECODER[q], path=variant, transcript=result["text"],
                pcm_sha256=hashlib.sha256(pcm).hexdigest(),
                units=len(rows), speaking_units=len(speech),
                talker_ms=talker,
                speech_unit_ms=[round(row["total_ms"], 3) for row in speech],
                decode_tokens=sum(r["generated_tokens"] for r in rows),
                decode_ms=round(sum(r["decode_ms"] for r in rows), 3))


def summary(rows):
    for quant in DECODER.values():
        group = [r for r in rows if r["quant"] == quant]
        if len({(r["pcm_sha256"], r["transcript"]) for r in group}) != 1:
            raise ValueError(f"{quant} output changed")
        for variant in ["scalar", "vector"]:
            samples = [r for r in group if r["path"] == variant]
            rate = statistics.median(r["decode_tokens"] * 1000 / r["decode_ms"] for r in samples)
            print(quant, variant, len(samples), "runs.", round(rate, 2), "decode tok/s. Medians in ms",
                  "talker", round(statistics.median(sum(r["talker_ms"]) for r in samples), 2),
                  "speaking units", round(statistics.median(sum(r["speech_unit_ms"]) for r in samples), 2),
                  "first", round(statistics.median(r["speech_unit_ms"][0] for r in samples), 2))


def capture(args):
    args.output.mkdir(parents=True, exist_ok=False)
    rows = []
    for i, (q, mode) in enumerate(ORDER):
        prefix = args.output / str(i)
        env = os.environ.copy()
        env["MCPMO_METRICS_FILE"] = str(prefix.with_suffix(".jsonl"))
        env.pop("MCPMO_DISABLE_AVX512_HEAD", None)
        if mode == "s":
            env["MCPMO_DISABLE_AVX512_HEAD"] = "1"
        with prefix.with_suffix(".json").open("w") as out, prefix.with_suffix(".log").open("w") as log:
            subprocess.run([args.gufo, "speak", "--mode", "chat", "--context", "8192",
                            "--model", args.weights / f"MiniCPM-o-5_5-{DECODER[q]}.gguf",
                            "--voice", args.weights / "assets/ref_audio_en_16k.wav",
                            "--audio", args.input, "--output", prefix.with_suffix(".wav"),
                            "--format", "json"], env=env, stdout=out, stderr=log, check=True)
        active = "AVX-512 speech output head active" in prefix.with_suffix(".log").read_text()
        if active != (mode == "v"):
            raise RuntimeError(f"{prefix} unexpected speech projection path")
        rows.append(measure(prefix, q, "scalar" if mode == "s" else "vector"))
    (args.output / "head.json").write_text(json.dumps(rows, indent=2) + "\n")
    summary(rows)


if __name__ == "__main__":
    if len(sys.argv) == 2 and not sys.argv[1].startswith("-"):
        summary(json.loads(Path(sys.argv[1]).read_text()))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--weights", type=Path, required=True)
        parser.add_argument("--gufo", default="gufo")
        parser.add_argument("--input", type=Path, required=True)
        parser.add_argument("--output", type=Path, required=True)
        capture(parser.parse_args())
