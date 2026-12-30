#!/usr/bin/env python3
"""Pair MCPMO_PROFILE_UNITS=1 server counters with one video_sweep.py socket run.

Use --fixtures VIDEO_SCENES to check the original PNGs, microphone and policy.
--build labels the server used. fps and visual_per_s use the 16-second input
clock. wall_fps includes final drain through the clear acknowledgement.
outstanding_units counts fully sent units still awaiting completion at each
send, including the current unit. It measures client-visible work in flight.
"""
import argparse
import json
import math
from pathlib import Path
import re
import struct

from receipts import ms, record
from socket_replay import digest, fixture


CASES = ("video-base video-360-1 video-540-1 video-720-1 video-1080-1 "
         "video-1080-2 video-1080-4 video-720-2 video-720-4").split()
MODES = {"video": CASES, "reverse": CASES[::-1], "low": ["video-540-1", "video-1080-1"],
         "tile": ["video-1080-1"], "batch": ["video-1080-1", "video-1080-2", "video-1080-4"]}
VISUAL = re.compile(r"packed image encoded in\s+([\d.]+) ms by vision \((\d+) chunks, (\d+) total tokens")
UNIT = re.compile(r"\[mcpmo-unit\] (seq=\d+ .*?total_ms=[\d.]+)")


def sessions(lines):
    block, visual = [], None
    for line in lines:
        if found := VISUAL.search(line):
            if visual:
                raise ValueError("two vision results for a single unit")
            visual = dict(encoder_ms=float(found[1]), chunks=int(found[2]), visual_tokens=int(found[3]))
        if found := UNIT.search(line):
            frame = dict(v.split("=", 1) for v in found[1].split())
            seq = int(frame["seq"])
            if seq == 1 and block:
                yield block
                block = []
            if seq != len(block) + 1 or (frame["image_status"] == "accepted") != bool(visual):
                raise ValueError(f"profile discontinuity or missing visual tokens at {seq}")
            for key, value in list(frame.items()):
                if key.endswith("_ms"):
                    frame[key] = float(value)
                if key.endswith("_tokens") or key == "seq":
                    frame[key] = int(value)
            if visual:
                frame.update(visual)
                visual = None
            block.append(frame)
    if visual:
        raise ValueError("missing final profile")
    if block:
        yield block


def rate(tokens, elapsed):
    return round(1000*tokens/elapsed, 2) if elapsed else None


def check_fixture(root, name, data, height):
    steps = list(fixture(root, name))
    policy = json.loads((root / "speech.json").read_text())["system"]
    config = dict(output_modalities=["audio"], instructions=policy)
    if (digest(b"".join(pcm for pcm, _ in steps)) != data["input_sha256"] or
            digest(json.dumps(config).encode()) != data["session_update_sha256"]):
        raise ValueError(f"{name} microphone or session differs from fixture")
    for (pcm, entry), unit in zip(steps, data["units"], strict=True):
        seq = unit["seq"]
        if (unit["pcm_sha256"] != digest(pcm) or unit["listen"] != entry.get("listen", False) or
                entry.get("image_seq") != unit.get("image_seq") or
                ("image" in entry) != ("image_sha256" in unit)):
            raise ValueError(f"{name} unit {seq} differs from fixture")
        if "image" in entry:
            png = entry["image"]
            if (not png.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") or len(png) < 24 or
                    struct.unpack(">II", png[16:24]) != (height*16//9, height)):
                raise ValueError(f"{name} unit {seq} wrong PNG dimensions")
            if entry["image_seq"] != seq or digest(png) != unit.get("image_sha256"):
                raise ValueError(f"{name} unit {seq} wrong picture or target")


def check_profile(path, frame, unit):
    receipt = unit["processed"]
    # Streaming speech can publish the processed event before synthesis ends.
    # LISTEN steps already have their final wall time there. The native log
    # prints three fractional digits in ms. Replies carry exact token counts.
    if (any(frame[key] != receipt[key] for key in ("seq", "decision", "image_status")) or
            (frame["decision"] == "listen" and
             not math.isclose(frame["total_ms"], receipt["total_ms"], abs_tol=.001, rel_tol=0))):
        raise ValueError(f"{path} profile does not match server receipt at unit {unit['seq']}")
    reply = unit.get("reply")
    if reply is not None or frame["decision"] == "speak":
        # A processed receipt can precede PCM. Only response.done carries
        # the final provider total on hosts that advertise unit timings.
        if reply is not None and "timings" in reply:
            times = reply["timings"]
            total = times.get("total_ms") if isinstance(times, dict) else None
            if (type(total) not in (int, float) or total <= 0 or not math.isfinite(total) or
                    not math.isclose(total, frame["total_ms"], abs_tol=.001, rel_tol=0) or
                    any(type(times[k]) not in (int, float) or not 0 <= times[k] <= total
                        for k in ("first_text_ms", "first_audio_ms") if k in times)):
                raise ValueError(f"{path} invalid provider timing at unit {unit['seq']}")
        usage = (reply or {}).get("usage") or {}
        if (usage.get("input_tokens") != frame["prefill_tokens"] or
                usage.get("output_tokens") != frame["generated_tokens"]):
            raise ValueError(f"{path} evaluation counters do not match usage at unit {unit['seq']}")


def timing(data, images):
    rows = data["units"]
    elapsed = data["elapsed_s"]
    sent = [u["sent_s"] for u in rows]
    finished = [u["reply"]["done_s"] if "reply" in u else u["processed_s"] for u in rows]
    if (not math.isfinite(elapsed) or elapsed <= 0 or sent != sorted(sent) or finished != sorted(finished) or
            not all(0 <= t <= elapsed for t in sent + finished)):
        raise ValueError("invalid send, completion or elapsed time")
    lag = [1000*(t-i) for i, t in enumerate(finished, 1)]
    outstanding = [sum(t > at for t in finished[:i]) for i, at in enumerate(sent, 1)]
    return dict(image_count=images, wall_fps=round(images/elapsed, 5),
                drain_ms=round(1000*(elapsed-sent[-1]), 2),
                end_lag_series_ms=[round(t, 2) for t in lag],
                mean_end_lag_ms=round(sum(lag)/len(lag), 2),
                outstanding_units=outstanding, peak_outstanding_units=max(outstanding))


def analyze(name, path, frames, fixtures=None, slice_cap=None):
    data = json.loads(path.read_text())
    r = record(path)
    if name != r["case"] or not r["paced"] or r["units"] != 16 or len(frames) != 16:
        raise ValueError(f"{path} expected 16 paced units")
    units = data["units"]
    if (r["mode"] != "audio" or r.get("cancelled_units") or data.get("calls") or
            any(u["listen"] != (u["seq"] <= 3) or "text_sha256" in u for u in units)):
        raise ValueError(f"{path} unexpected output mode, reply cancellation or input plan")
    height, stride = (0, 0) if name == "video-base" else map(int, name.split("-")[1:])
    targets = list(range(1, 17, stride)) if stride else []
    if r["images"] != [[i, "accepted"] for i in targets]:
        raise ValueError("expected every scheduled frame to be accepted")
    for frame, unit in zip(frames, units, strict=True):
        check_profile(path, frame, unit)
    hashes = [u.get("image_sha256") for u in units if u["seq"] in targets]
    if (not all(hashes) or len(set(hashes)) != len(targets) or
            any("image_sha256" in u for u in units if u["seq"] not in targets)):
        raise ValueError("expected unique frames")
    if fixtures is not None:
        check_fixture(fixtures, name, data, height)
    # Older servers only exposed the run-level CLI setting. Mark this
    # distinction so an inferred limit is never presented as a wire receipt.
    applied = [u["processed"].get("image_max_slices") for u in units]
    default = (data.get("duplex") or {}).get("image_default_slices")
    has_receipts = default is not None or any("image_max_slices" in u["processed"] for u in units)
    if has_receipts:
        expected = slice_cap if slice_cap is not None else applied[0]
        if ((default is not None and targets and default != expected) or
                any(type(n) is not int or n != (expected if i in targets else 0)
                    for i, n in enumerate(applied, 1))):
            raise ValueError(f"{path} applied slice cap differs from run")
    v = [f for f in frames if "visual_tokens" in f]
    gen = sum(f["generated_tokens"] for f in frames)
    dec = sum(f["decode_ms"] for f in frames)
    pref = sum(f["prefill_tokens"] for f in frames)
    p_ms = sum(f["prefill_ms"] for f in frames)
    if not gen or not dec or not pref or not p_ms:
        raise ValueError(f"{path} missing evaluation counters")
    visual = sum(f["visual_tokens"] for f in v)
    total = sum(f["total_ms"] for f in frames)
    result = {k: r.get(k) for k in ("case", "provider", "model", "input_sha256", "session_update_sha256",
              "output_sha256", "units", "samples", "text", "context", "elapsed_s", "send_lag_ms",
              "late_units", "last_lag_ms", "end_lag_ms", "first_text_s", "first_signal_s",
              "joins", "within_turn_ms")}
    result.update(timing(data, len(v)))
    last = units[-1]["processed"]
    result.update(width=height*16//9, height=height, fps=len(v)/len(frames),
                  fixture_verified=fixtures is not None,
                  applied_slice_cap=applied[0] if targets else None,
                  speak_units=sum(f["decision"] == "speak" for f in frames),
                  turn_open_at_end=last["decision"] == "speak" and not last.get("turn_end"),
                  visual_per_frame=sorted({f["visual_tokens"] for f in v}),
                  chunks=sorted({f["chunks"] for f in v}), visual_per_s=visual/len(frames),
                  encode_ms=ms(f["encoder_ms"] for f in v), picture_step_ms=ms(f["total_ms"] for f in v),
                  prefill_tokens=pref, prefill_ms=round(p_ms, 3), prefill_tps=rate(pref, p_ms),
                  decode_tokens=gen, decode_ms=round(dec, 3), decode_tps=rate(gen, dec),
                  mean_step_ms=round(total/len(frames), 2), over_budget=sum(f["total_ms"]>1000 for f in frames),
                  context_per_s=round((r["context"][2]-r["context"][0]) / (len(frames)-1), 2),
                  caller_end_s=round(max(u.get("caller_end_s", 0) for u in data["units"]), 4))
    if r.get("first_signal_s") is not None:
        result["gap_ms"] = round(1000*(r["first_signal_s"]-result["caller_end_s"]), 1)
    return result


def compare(directory, logfile, order, fixtures=None, build=None):
    cap = 1 if order == "low" else 6
    with logfile.open() as f:
        rows = [analyze(name, directory/f"{name}.json", block, fixtures, cap)
                for name, block in zip(MODES[order], sessions(f), strict=True)]
    if len({(r["model"], r["input_sha256"], r["session_update_sha256"]) for r in rows}) != 1:
        raise ValueError("model, microphone or session changed")
    for row in rows:
        row.update(slice_cap=cap, build=build)
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("log", type=Path)
    p.add_argument("--order", default="video", choices=list(MODES))
    p.add_argument("--fixtures", type=Path, help="video_sweep.py output directory")
    p.add_argument("--build", help="server build label or store path from the run log")
    args = p.parse_args()
    for row in compare(args.directory, args.log, args.order, args.fixtures, args.build):
        print(json.dumps(row, separators=(",", ":"), allow_nan=False))
