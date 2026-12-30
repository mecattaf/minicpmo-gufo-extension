#!/usr/bin/env python3
"""Replay a recorded caller at one-second intervals through the Gufo duplex CLI."""
import argparse
import array
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import wave

RATE = 16000
CLOCK = time.monotonic


def read_caller(path):
    with wave.open(str(path), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, RATE):
            raise ValueError(f"{path}: expected mono signed 16-bit 16 kHz WAV")
        pcm = audio.readframes(audio.getnframes())
        if not pcm:
            raise ValueError(f"{path}: empty WAV")
        return pcm


def build_units(pcm, repeat_at, tail):
    if repeat_at:
        if repeat_at * RATE * 2 < len(pcm):
            raise ValueError("Second utterance overlaps the first caller utterance")
        pcm = pcm.ljust(repeat_at * RATE * 2, b"\0") + pcm
    step = RATE * 2
    pcm = pcm.ljust(((len(pcm) + step - 1) // step + tail) * step, b"\0")
    return [pcm[i:i + step] for i in range(0, len(pcm), step)]


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p) - 1] if values else None


def summarize(rows, chunks, caller_s):
    # The native LLM timer covers single-token evaluations, including control tokens.
    counts = sum(r["generated_tokens"] for r in rows)
    ms = sum(r["decode_ms"] for r in rows)
    speech = [r for r in rows if r["is_speak"]]
    total = [r["total_ms"] for r in rows]
    if not speech or not counts or ms <= 0 or not chunks:
        raise ValueError("No verifiable speech, audio or LLM decode measurements")
    if len(chunks) != len(rows):
        raise ValueError("Number of input units differs from measured units")
    if not all(math.isfinite(x) and x >= 0 for x in total):
        raise ValueError("Invalid unit timings")
    return {
        "units": len(rows),
        "decisions": "".join("S" if r["is_speak"] else "L" for r in rows),
        "spoken_units": len(speech),
        "generated_tokens": counts,
        "decode_ms": round(ms, 2),
        "decode_tokens_per_sec": round(1000 * counts / ms, 2),
        "generated_tokens_per_compute_sec": round(1000 * counts / sum(total), 2),
        "decision_p95_ms": percentile([r["decision_ms"] for r in rows], .95),
        "unit_p50_ms": percentile(total, .50),
        "unit_p95_ms": percentile(total, .95),
        "speak_unit_p95_ms": percentile([r["total_ms"] for r in speech], .95),
        "units_over_1s": sum(x > 1000 for x in total),
        "max_input_lag_ms": round(max(chunks), 2),
        "caller_duration_s": caller_s,
        "pcm_samples": sum(r["pcm_samples"] for r in rows),
    }


def capture(reader, dest, results):
    samples = 0
    peak = 0
    with os.fdopen(reader, "rb", buffering=0) as pipe, wave.open(str(dest), "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        extra = b""
        while data := pipe.read(8192):
            now = CLOCK()
            data = extra + data
            extra = data[len(data) // 2 * 2:]
            data = data[:len(data) // 2 * 2]
            if not data:
                continue
            results.setdefault("first_pcm", now)
            out.writeframesraw(data)
            samples += len(data) // 2
            values = array.array("h", data)
            if sys.byteorder == "big":
                values.byteswap()
            peak = max(peak, abs(min(values)), abs(max(values)))
            if peak >= 256:
                results.setdefault("audible", now)
        if extra:
            raise ValueError("Truncated output sample")
    results.update(samples=samples, peak=peak)


def run(args):
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    caller = read_caller(args.input)
    units = build_units(caller, args.repeat_at, args.tail)
    metrics = out / "units.jsonl"
    reader, writer = os.pipe()
    cmd = [args.gufo, "speak", "--model", str(args.model.resolve()), "--mode", "chat",
           "--voice", str(args.voice.resolve()), "--context", str(args.context),
           "--audio", "-", "--output", f"/dev/fd/{writer}", "--max-frames", str(len(units))]
    env = dict(os.environ, MCPMO_METRICS_FILE=str(metrics))
    captured = {}
    lag = []
    with (out / "engine.log").open("wb") as log:
        launch = CLOCK()
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=log, stderr=log,
                              pass_fds=(writer,), env=env, cwd=out) as proc:
            os.close(writer)
            thread = threading.Thread(target=capture, args=(reader, out / "reply.wav", captured))
            thread.start()
            try:
                while not metrics.exists():
                    if proc.poll() is not None or CLOCK() - launch > 180:
                        raise RuntimeError(f"Initialization failed. See {out}/engine.log")
                    time.sleep(.025)
                start = CLOCK()
                for i, unit in enumerate(units):
                    deadline = start + i + 1
                    time.sleep(max(0, deadline - CLOCK()))
                    proc.stdin.write(unit)
                    proc.stdin.flush()
                    lag.append((CLOCK() - deadline) * 1000)
                proc.stdin.close()
                if proc.wait(timeout=90):
                    raise RuntimeError(f"Gufo failed. See {out}/engine.log")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                thread.join(timeout=10)
    rows = [json.loads(line) for line in metrics.read_text().splitlines()]
    result = summarize(rows, lag, len(caller) / (2 * RATE))
    if "audible" not in captured or captured.get("samples") != result["pcm_samples"]:
        raise ValueError(f"Silent, incomplete or miscounted audio output {captured}")
    result.update(model=args.model.name, context=args.context, repeat_at_s=args.repeat_at,
                  init_s=round(start - launch, 3), peak_pcm=captured["peak"],
                  first_audio_s=round(captured["audible"] - start, 3),
                  first_audio_after_caller_ms=round(1000 * (captured["audible"] - start
                                                           - result["caller_duration_s"]), 2))
    report = json.dumps(result, indent=2, allow_nan=False)
    print(report)
    (out / "summary.json").write_text(report + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gufo", default="gufo", help="absolute executable path or gufo on PATH")
    for option in ("model", "voice", "input", "output"):
        parser.add_argument("--" + option, required=True, type=Path)
    parser.add_argument("--context", type=int, default=8192)
    parser.add_argument("--repeat-at", type=int, default=0, help="repeat caller at this second")
    parser.add_argument("--tail", type=int, default=12, help="silent seconds after caller")
    args = parser.parse_args()
    if args.tail < 0 or args.repeat_at < 0:
        parser.error("tail and repeat-at must be nonnegative")
    run(args)
