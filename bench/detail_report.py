#!/usr/bin/env python3
"""Verify the paced audio and unpaced text detail_session.py captures at the start of one log.

Run detail_report.py LOG AUDIO_DIR TEXT_DIR > detail.jsonl with MCPMO_PROFILE_UNITS=1
enabled on the server. Later sessions in the same log are ignored. Matching input
hashes establish identical encoded pictures across the indicated units. For a cache
hit, visual tokens and chunks describe the reused embedding, encode_ms is null and
vpm_ms includes the cache lookup. All picture timings use the native wall clock.
"""
import argparse
import json
from pathlib import Path
import re

from receipts import ms, record
from report_walk import extract
from socket_replay import check, processed
from video_report import UNIT, VISUAL, check_profile, timing


CACHE = re.compile(r"\[prof\] identical image index=(\d+) slices=(\d+)")
ENCODER = re.compile(r"\[prof\] encoder index=(\d+) VPM=([\d.]+)ms APM=([\d.]+)ms wall=([\d.]+)ms")
# Each scheduled annotation contains (input image, explicit slice hint).
PLAN = {1: ("screen", None), 2: ("screen", 6), 3: ("screen", 6), 4: ("screen", None),
        5: ("crop", 1), 6: (None, None), 20: ("screen", 1), 21: ("changed", 6), 22: ("changed", None)}
REJECTED = {"zero", "negative", "excess", "huge", "fraction", "boolean", "string", "absent", "ordinary"}


def profile(lines):
    """Read exactly 38 ordered native units, each with a separate encoder profile."""
    frames, visual, encoder = [], None, None
    for line in lines:
        seq = len(frames) + 1
        encoded, hit = VISUAL.search(line), CACHE.search(line)
        if encoded or hit:
            if visual or (encoded and hit):
                raise ValueError(f"duplicate vision profile at {seq}")
            if hit:
                if seq != 3 or (int(hit[1]), int(hit[2])) != (3, 6):
                    raise ValueError(f"unexpected cache hit at {seq}")
                previous = frames[-1]
                visual = dict(reused_from=2, encode_ms=None, chunks=previous["chunks"],
                              visual_tokens=previous["visual_tokens"])
            else:
                visual = dict(reused_from=None, encode_ms=float(encoded[1]),
                              chunks=int(encoded[2]), visual_tokens=int(encoded[3]))
        if match := ENCODER.search(line):
            if encoder or int(match[1]) != seq:
                raise ValueError(f"misordered encoder at {seq}")
            encoder = dict(vpm_ms=float(match[2]), apm_ms=float(match[3]), encoder_wall_ms=float(match[4]))
        if not (match := UNIT.search(line)):
            continue
        frame = dict(v.split("=", 1) for v in match[1].split())
        for key, value in frame.items():
            if key.endswith("_ms"):
                frame[key] = float(value)
            elif key.endswith("_tokens") or key == "seq":
                frame[key] = int(value)
        if frame["seq"] != seq or not encoder:
            raise ValueError(f"missing unit or encoder profile at {seq}")
        if bool(visual) != (frame["image_status"] == "accepted"):
            raise ValueError(f"vision profile mismatch at {seq}")
        if visual and ((seq == 3) != bool(visual["reused_from"]) or
                       visual["chunks"] < 1 or visual["visual_tokens"] < 1):
            raise ValueError(f"invalid cache or visual counters at {seq}")
        frame.update(encoder)
        if visual:
            frame.update(visual)
        frames.append(frame)
        visual = encoder = None
        if seq == 38:
            return frames
    raise ValueError("incomplete detail session")


def questions(data):
    for start, end, expected in ((7, 19, "7284"), (23, 38, "5932")):
        units = data["units"][start-1:end]
        caller_end = max(u.get("caller_end_s", 0) for u in units)
        signal = next((c["sound_start_s"] for c in data["chunks"]
                       if start <= c["seq"] <= end and c["sound_start_s"] is not None), None)
        text, matched = "", None
        for u in units:
            reply = u.get("reply", {})
            fragment = reply.get("text", "")
            for offset, when in reply.get("offsets", []):
                if matched is None and extract("build_id", text + fragment[:offset]) == expected:
                    matched = when
            text += fragment
        value = extract("build_id", text)
        correct = value == expected if value is not None else None
        # A first sound can be filler. Time an answer only if the final
        # transcript supports the same unambiguous reading, including words.
        result = dict(expected=expected, text=text, observed=value, correct=correct)
        if data["paced"] and caller_end:
            result["gap_ms"] = round(1000*(signal-caller_end), 1) if signal is not None else None
            result["answer_text_ms"] = round(1000*(matched-caller_end), 1) if correct and matched else None
        yield result


def review(directory, mode, frames):
    path = directory / "inspection.json"
    data = json.loads(path.read_text())
    summary = record(path)
    check(summary, case="inspection", mode=mode, paced=mode == "audio", units=38)
    check(data["duplex"], vision=True, image_default_slices=1, image_max_slices=6,
          annotations=True, application_events=False, tool_receipts=False, interrupt=True)
    if (set(data["rejections"]) != REJECTED or data["calls"] or summary.get("cancelled_units")
            or bool(summary["samples"]) != (mode == "audio")):
        raise ValueError(f"{mode} incomplete rejection or response checks")

    pictures, hashes = [], {}
    for unit, frame in zip(data["units"], frames, strict=True):
        seq = unit["seq"]
        source, hint = PLAN.get(seq, (None, None))
        quiet = seq in PLAN
        check(unit, listen=quiet, image_seq=seq if quiet else None, image_max_slices=hint,
              capture_ms=(seq-1)*1000 if quiet else None, event_id=f"unit-{seq}" if quiet else None)
        receipt = unit["processed"]
        processed(receipt, unit, "inspection", True)
        check(receipt, text_accepted=False, interrupt=False, consumed_events=[], consumed_results=[],
              image_max_slices=(hint or 1) if source else 0)
        check_profile(path, frame, unit)
        if frame["total_ms"] + .001 < receipt["total_ms"]:
            raise ValueError(f"{mode} profile ends before receipt at {seq}")
        digest = unit.get("image_sha256")
        if source:
            if not digest or hashes.setdefault(source, digest) != digest:
                raise ValueError(f"{mode} inconsistent picture at {seq}")
        elif digest is not None:
            raise ValueError(f"{mode} unexpected picture at {seq}")
        if quiet:
            pictures.append(dict(seq=seq, source=source, hint=hint, applied=receipt["image_max_slices"],
                                 status=receipt["image_status"], reused_from=frame.get("reused_from"),
                                 chunks=frame.get("chunks", 0), visual_tokens=frame.get("visual_tokens", 0),
                                 encode_ms=frame.get("encode_ms"), vpm_ms=frame["vpm_ms"],
                                 apm_ms=frame["apm_ms"], encoder_wall_ms=frame["encoder_wall_ms"],
                                 prefill_tokens=frame["prefill_tokens"], prefill_ms=frame["prefill_ms"],
                                 decode_tokens=frame["generated_tokens"], decode_ms=frame["decode_ms"],
                                 receipt_ms=receipt["total_ms"], step_ms=frame["total_ms"]))
    if len(set(hashes.values())) != 3:
        raise ValueError("expected distinct screen, crop and changed images")
    summary.update(pictures=pictures, image_hashes=hashes, questions=list(questions(data)),
                   step_ms=ms(f["total_ms"] for f in frames),
                   visual_tokens=sum(p["visual_tokens"] for p in pictures))
    if data["paced"]:
        summary.update(timing(data, sum(bool(pic["source"]) for pic in pictures)))
        for pic in pictures:
            pic["end_lag_ms"] = summary["end_lag_series_ms"][pic["seq"]-1]
    return summary


def compare(log, audio, text):
    with log.open() as source:
        rows = [review(directory, mode, profile(source))
                for directory, mode in ((audio, "audio"), (text, "text"))]
    for key in ("model", "input_sha256", "image_hashes"):
        if not rows[0][key] or rows[0][key] != rows[1][key]:
            raise ValueError(f"mismatched {key} across sessions")
    for left, right in zip(rows[0]["pictures"], rows[1]["pictures"], strict=True):
        if any(left[k] != right[k] for k in ("chunks", "visual_tokens")):
            raise ValueError(f"mismatched visual counters at unit {left['seq']}")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("audio", type=Path)
    parser.add_argument("text", type=Path)
    args = parser.parse_args()
    for row in compare(args.log, args.audio, args.text):
        print(json.dumps(row, separators=(",", ":"), allow_nan=False))
