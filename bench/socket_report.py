#!/usr/bin/env python3
"""Summarize synthetic socket traces. Activity is a threshold crossing, not word alignment."""
import argparse
import hashlib
import json
import wave
from pathlib import Path

from timeline import bounds


RATE = 24000


def check_wav(trace, path):
    """Verify every reported activity interval against the raw model output."""
    digest = hashlib.sha256()
    with wave.open(str(path), "rb") as wav:
        if wav.getparams()[:3] != (1, 2, RATE):
            raise ValueError(f"{path} expected 24 kHz mono PCM16")
        for c in trace["chunks"]:
            pcm = wav.readframes(c["samples"])
            if len(pcm) != 2 * c["samples"]:
                raise ValueError(f"{path} short output")
            digest.update(pcm)
            activity = bounds(pcm) or (None, None)
            for name, offset in zip(("sound_start_s", "sound_end_s"), activity):
                marker = c[name]
                if (offset is None) != (marker is None) or (offset is not None and
                        abs(marker - c["arrival_s"] - c["queue_s"] - offset) > .5 / RATE):
                    raise ValueError(f"{path} unexpected {name} in unit {c['seq']}")
        if wav.readframes(1) or digest.hexdigest() != trace["output_sha256"]:
            raise ValueError(f"{path} does not match trace")


def schedule(chunks, buffer_ms=None):
    """Immediate FIFO, or the talk.py 20 ms clock with a reserve at empty starts."""
    end = 0
    for chunk in chunks:
        arrival = chunk["arrival_s"]
        if buffer_ms is None:
            start = max(round(arrival * RATE), end)
        else:
            # Compare times in seconds as in render.buffered. ceil(.14*50)
            # can otherwise slip to the following block by rounding.
            frame = int(arrival * 50)
            tick = (frame + (frame / 50 < arrival)) * (RATE // 50)
            start = end if end > tick else tick + 24 * buffer_ms
            if start + chunk["samples"] - tick > 5 * RATE:
                raise ValueError("the example client would exceed its five-second queue")
        # Preserve signal-free padding inside the generated PCM. Shift only
        # playback time relative to the original unbuffered FIFO.
        original = arrival + chunk["queue_s"]
        played = dict(chunk, start_sample=start, starved_s=(start-end) / RATE if end else 0)
        for field in ("sound_start_s", "sound_end_s"):
            if chunk[field] is not None:
                played[field] = (start + round((chunk[field] - original) * RATE)) / RATE
        yield played
        end = start + chunk["samples"]


def summarize(trace, buffer_ms=None):
    units = [u for u in trace["units"] if "processed" in u]
    result = dict(case=trace["case"], mode=trace["mode"], model=trace.get("model"),
                  provider=trace.get("provider"), completed=trace["completed"],
                  paced=trace["paced"], processed=trace.get("processed_count", len(units)))
    if "failure" in trace:
        result["failure"] = trace["failure"]
    if not units:
        return result
    contexts = [u["processed"]["context_tokens"] for u in units]
    result.update(context_first=contexts[0], context_last=contexts[-1], context_peak=max(contexts),
                  context_decreases=[u["seq"] for u, n in zip(units[1:], contexts[:-1], strict=True)
                                     if u["processed"]["context_tokens"] < n],
                  quiet=sum(u["listen"] for u in units))
    if trace["paced"]:
        result.update(max_send_lag_ms=max(u.get("max_send_lag_ms", 0) for u in units),
                      peak_backlog_ms=max(u.get("backlog_ms", 0) for u in units),
                      last_backlog_ms=units[-1].get("backlog_ms"))
    turns = {}
    for u in units:
        r = u.get("reply")
        if not r or not (r["text"] or r["samples"]):
            continue
        key = u["processed"]["turn_id"]
        turn = turns.setdefault(key, dict(turn_id=key, start_seq=u["seq"], text="", samples=0))
        turn["end_seq"] = u["seq"]
        turn["text"] += r["text"]
        turn["samples"] += r["samples"]
        if "first_text_s" in r:
            turn.setdefault("first_text_s", r["first_text_s"])
    result["turns"] = list(turns.values())
    if trace["case"] in ("hold", "stop") and len(units) >= 7:
        before = units[5]["processed"]
        result["observed_mid_reply"] = before["decision"] == "speak" and not before["turn_end"]
        # A textless PCM tail can appear under a *new* turn ID on release.
        # The waveform alone cannot establish which words it contains.
        tail = []
        for u in units[11:]:
            reply = u.get("reply", {})
            if reply.get("text", "").strip():
                break
            if reply.get("samples"):
                tail.append(u["seq"])
        result["textless_on_release"] = tail
        result["textless_samples"] = sum(c["samples"] for c in trace["chunks"] if c["seq"] in tail)
    if not trace["paced"]:
        return result
    result["buffer_ms"] = buffer_ms
    active = []
    previous = None
    gaps = result["empty_within_turn"] = []
    for c in schedule(trace["chunks"], buffer_ms):
        tid = units[c["seq"] - 1]["processed"]["turn_id"]
        turn = turns[tid]
        if "max_empty_ms" in turn:
            gap = 1000 * c["starved_s"]
            turn["max_empty_ms"] = max(turn["max_empty_ms"], gap)
            if gap:
                row = units[c["seq"] - 1]
                join = dict(seq=c["seq"], turn_id=tid, inserted_ms=gap,
                            start_s=c["start_sample"] / RATE - c["starved_s"],
                            arrival_s=c["arrival_s"], native_ms=row["processed"].get("total_ms"),
                            send_lag_ms=row.get("max_send_lag_ms"))
                if previous["sound_end_s"] is not None and c["sound_start_s"] is not None:
                    total = c["sound_start_s"] - previous["sound_end_s"]
                    join["encoded_gap_ms"] = round((total - c["starved_s"]) * RATE) / 24
                gaps.append(join)
        else:
            turn["max_empty_ms"] = 0
        if c["sound_start_s"] is not None:
            turn.setdefault("first_sound_s", c["sound_start_s"])
            turn["last_sound_s"] = c["sound_end_s"]
            active.append((c["sound_start_s"], c["sound_end_s"], tid, c["seq"]))
        previous = c
    result["inserted_ms"] = sum(g["inserted_ms"] for g in gaps)
    if trace["case"] in ("hold", "stop") and len(units) >= 7:
        # Unit 7 starts the explicit listen-only phase. Already queued speech
        # can outlive that boundary, even when no new speech is generated.
        old = [t for t in turns.values() if t["start_seq"] < 7 and "last_sound_s" in t]
        result["old_sound_after_hold_ms"] = max(0, 1000 * (old[-1]["last_sound_s"] - 6)) if old else None
        result["textless_signal_s"] = [(a, b) for a, b, _, seq in active
                                       if seq in result["textless_on_release"]]
    windows = {"correction": (10, 22), "walk": (436, 454)}
    if trace["case"] in windows:
        # Fixed correction windows in mixed.py. Restrict to the first cycle
        # so later questions cannot shift the end of the correction.
        left, right = windows[trace["case"]]
        cue = [u for u in units if left <= u.get("caller_start_s", -1) < right]
        if cue:
            start, end = cue[0]["caller_start_s"], cue[-1]["caller_end_s"]
            result.update(cue_onset_s=start, cue_end_s=end)
            old = next((tid for a, b, tid, _ in active if a <= start < b), None)
            result["overlap_turn_id"] = old
            if old is not None:
                last = turns[old]["last_sound_s"]
                result["stale_ms"] = 1000 * (last - start)
                result["new_sound_ms"] = next((1000 * (a - end) for a, _, tid, _ in active
                                               if last <= a < right and tid != old), None)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-wav", action="store_true", help="verify matching WAVs beside JSON")
    parser.add_argument("--buffer-ms", type=int, help="simulate the 20 ms client with this reserve")
    parser.add_argument("traces", type=Path, nargs="+")
    args = parser.parse_args()
    if args.buffer_ms is not None and not 0 <= args.buffer_ms <= 500:
        parser.error("--buffer-ms must be 0 to 500")
    for path in args.traces:
        trace = json.loads(path.read_text())
        if args.check_wav:
            check_wav(trace, path.with_suffix(".wav"))
        print(json.dumps(summarize(trace, args.buffer_ms), ensure_ascii=False))
