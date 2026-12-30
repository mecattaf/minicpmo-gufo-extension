#!/usr/bin/env python3
"""Probe both installed Gufo providers without loading the model or starting inference.

python3 -B tests/prompt_cache.py --gufo result/bin/gufo --model /path/to/decoder.gguf
Use a verified stock model directory. Only its linked files and the metadata of
sparse synthetic GGUFs are read. The diagnostic guard stops valid probes before
the native loader. Run in an isolated test environment without GPU access.
"""
import argparse
from math import prod
import os
from pathlib import Path
from struct import pack
import subprocess
import tempfile


def string(value):
    return pack("<Q", len(value)) + value.encode("ascii")


def fixture(path, frames=12, steps=5, dtype=0, **changes):
    tensors = dict(spk_cb=(192,), conformer_cnn_cache=(512, 6, 1),
                   conformer_att_cache=(128, frames, 8, 10),
                   estimator_cnn_cache=(1024, 2, 16 * steps, 2),
                   estimator_att_cache=(128, frames, 128 * steps, 2))
    tensors.update(changes)
    with path.open("xb") as f:
        f.write(pack("<4sIQQ", b"GGUF", 3, len(tensors), 1))
        f.write(string("general.architecture") + pack("<I", 8) + string("t2w_prompt_cache"))
        offset = 0
        for key, shape in tensors.items():
            kind = dtype if key == "spk_cb" else 0
            f.write(string("prompt_cache." + key))
            f.write(pack("<I" + "Q" * len(shape) + "IQ", len(shape), *shape, kind, offset))
            offset += prod(shape) * (2 if kind == 1 else 4)
        f.truncate((f.tell() + 31) // 32 * 32 + offset)


def check(gufo, model, root):
    decoder = root / model.name
    for name in (model.name, "tts", "audio"):
        (root / name).symlink_to(model.parent / name)
    cache = root / "token2wav-gguf" / "prompt_cache.gguf"
    cache.parent.mkdir()
    source = model.parent / cache.parent.name
    for name in ("encoder.gguf", "flow_extra.gguf", "flow_matching.gguf", "causal_hift.gguf"):
        (cache.parent / name).symlink_to(source / name)
    voice = root / "empty.wav"
    voice.touch()
    env = dict(PATH=os.environ["PATH"], HOME=str(root), TMPDIR=str(root),
               TTS_SAVE_HIDDEN_STATES_DIR="")
    commands = [
        (["speak", "--mode", "chat", "--audio", "-", "--voice", voice, "--output", root / "out.wav"],
         b"no speech model claims"),
        (["serve", "asr", "--host", "127.0.0.1", "--port", "0", "--minicpmo-voice", voice],
         b"no ASR provider recognized"),
    ]
    cases = [
        ("stock", True, None),
        ("native", True, {}),
        ("python", True, dict(spk_cb=(192, 1), frames=304)),
        ("odd", False, dict(frames=301)),
        ("mismatched", False, dict(frames=302, conformer_att_cache=(128, 300, 8, 10))),
        ("ten-steps", False, dict(steps=10)),
        ("speaker-rank", False, dict(frames=302, spk_cb=(192, 1, 2))),
        ("speaker-type", False, dict(frames=302, dtype=1)),
        ("conformer", False, dict(frames=302, conformer_cnn_cache=(512, 5, 1))),
        ("estimator", False, dict(frames=302, estimator_cnn_cache=(1024, 2, 160, 2))),
    ]
    for case, valid, options in cases:
        if options is None:
            cache.symlink_to(source / cache.name)
        else:
            fixture(cache, **options)
        for cmd, rejected in commands:
            result = subprocess.run([gufo, *cmd, "--model", decoder, "--context", "8192"],
                                    cwd=root, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
            expected = b"Unset TTS_SAVE_HIDDEN_STATES_DIR for live duplex" if valid else rejected
            if result.returncode <= 0 or expected not in result.stdout:
                raise RuntimeError(f"{case} failed for {cmd[0]} (exit {result.returncode})")
        cache.unlink()
    print(f"{len(cases)} prompt cache checks passed on each provider")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gufo", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="minicpmo-prompt-", dir="/tmp") as work:
        check(args.gufo.absolute(), args.model.absolute(), Path(work))
