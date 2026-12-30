#!/usr/bin/env python3
"""Verify synthetic Gufo socket traces, then emit compact reviewable evidence."""
import argparse
import json
from math import ceil
from pathlib import Path
from statistics import median

from socket_report import check_wav, summarize


def ms(values):
    samples = sorted(values)
    if not samples:
        return None
    return [round(f, 2) for f in (median(samples), samples[ceil(.95 * len(samples)) - 1], samples[-1])]


def record(path):
    data = json.loads(path.read_text())
    rows = data["units"]
    if not data["completed"] or data["processed_count"] != len(rows) or not rows:
        raise ValueError(f"{path} missing completion")
    if path.with_suffix(".wav").exists():
        check_wav(data, path.with_suffix(".wav"))
    elif "score" not in data:
        raise ValueError(f"{path} missing WAV, rerun with --wav")
    for i, row in enumerate(rows, 1):
        m = row["processed"]
        if (row["seq"], m["seq"], m["sample_start"], m["sample_end"]) != (i, i, 24000*(i-1), 24000*i):
            raise ValueError(f"{path} sequence discontinuity at {i}")
        if (m["listen_only"] != row["listen"] or
                m.get("interrupt", False) != row.get("interrupt", False) or
                m["text_accepted"] != bool(row.get("text_sha256"))):
            raise ValueError(f"{path} metadata mismatch at {i}")
        if row["listen"] and (m["decision"] != "listen" or row.get("reply")):
            raise ValueError(f"{path} quiet violation at {i}")
    r = summarize(data)
    chunks = data["chunks"]
    receipts = [row["processed"] for row in rows]
    spoken = [row for row in rows if row.get("reply", {}).get("first_text_s") is not None]
    delays = [(c["arrival_s"] - rows[c["seq"]-1]["reply"]["first_text_s"])*1000 for c in chunks
              if "first_text_s" in rows[c["seq"]-1]["reply"]]
    result = {k: data[k] for k in ("case", "provider", "mode", "model", "paced", "input_sha256", "output_sha256",
                                  "session_update_sha256", "rejections", "cancel", "tool", "score") if k in data}
    result.update(units=len(rows), quiet=r["quiet"], samples=sum(c["samples"] for c in chunks),
                  images=[[u["seq"], u["image_status"]] for u in receipts if u["image_status"] != "none"],
                  text=[[row["seq"], row["reply"]["text"]] for row in spoken],
                  context=[r["context_first"], r["context_peak"], r["context_last"]],
                  decreases=r["context_decreases"], elapsed_s=round(data["elapsed_s"], 3),
                  receipt_ms=ms(u["total_ms"] for u in receipts),
                  decision_ms=ms(u["decision_ms"] for u in receipts),
                  audio_after_text_ms=ms(delays))
    for k in ("textless_samples", "observed_mid_reply", "interrupt_processed_ms", "old_sound_after_hold_ms"):
        if k in r and r[k] is not None:
            result[k] = round(r[k], 2) if isinstance(r[k], float) else r[k]
    cancelled = [u["seq"] for u in rows if u.get("reply", {}).get("status") == "cancelled"]
    if cancelled:
        # Keep raw deltas available to check optimistic UI behavior, but
        # identify them so they aren't concatenated into a spoken transcript.
        result["cancelled_units"] = cancelled
        result["cancelled_samples"] = sum(c["samples"] for c in chunks if c["seq"] in cancelled)
    if data["paced"]:
        finish = [row.get("reply", {}).get("done_s", row["processed_s"]) - row["seq"] for row in rows]
        result.update(end_lag_ms=ms(t*1000 for t in finish), last_lag_ms=round(finish[-1]*1000, 2),
                      late_units=sum(t>1 for t in finish),
                      send_lag_ms=ms(row["max_send_lag_ms"] for row in rows),
                      within_turn_ms=ms(g["inserted_ms"] for g in r["empty_within_turn"]),
                      joins=len(r["empty_within_turn"]))
        if spoken:
            result["first_text_s"] = round(spoken[0]["reply"]["first_text_s"], 4)
        signal = next((c["sound_start_s"] for c in chunks if c["sound_start_s"] is not None), None)
        if signal is not None:
            result["first_signal_s"] = round(signal, 4)
            if data["case"] in {"left-circle", "left-square", "right-circle", "right-square", "screen", "crop",
                                "combined", "alternating", "motion", "camera", "watch", "still", "switch"}:
                last = max(row.get("caller_end_s", 0) for row in rows)
                result["gap_ms"] = round(1000*(signal-last), 2)
        for k in ("cue_onset_s", "cue_end_s", "stale_ms", "new_sound_ms"):
            # A quiet pause can resume the same turn with new content.
            # Do not label its entire duration as stale speech.
            if k in r and r[k] is not None and data["case"] != "count-pause":
                result[k] = round(r[k], 4)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("traces", type=Path, nargs="+")
    for path in p.parse_args().traces:
        print(json.dumps(record(path), ensure_ascii=False, separators=(",", ":"), allow_nan=False))
