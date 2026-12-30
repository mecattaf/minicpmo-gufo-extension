#!/usr/bin/env python3
"""Check throughput experiments against an identical synthetic microphone replay."""
import argparse
from pathlib import Path
import json
import re
from statistics import median

from receipts import record


def compare(prior, early, device):
    baseline_cases = set(p.name for p in prior.glob("*.json"))
    if not baseline_cases:
        raise ValueError("empty baseline")
    for d in (early, device):
        if d and set(p.name for p in d.glob("*.json")) != baseline_cases:
            raise ValueError(f"{d} mismatched test set")
    reports = []
    for name in sorted(baseline_cases):
        cases = []
        for d in (prior, early, device):
            if not d:
                continue
            p = d / name
            data = json.loads(p.read_text())
            check = record(p)
            identity = {k: check[k] for k in ("input_sha256", "session_update_sha256", "model",
                                               "mode", "units", "paced", "images", "quiet")}
            marker = []
            for u in data["units"]:
                m = u["processed"]
                marker.append([m["seq"], m["decision"], m["turn_id"], m["turn_end"],
                               m["context_tokens"], u.get("reply", {}).get("samples")])
            identity["annotations"] = [[u.get(k) for k in ("text_sha256", "image_sha256", "listen",
                                                           "interrupt")] for u in data["units"]]
            chunks = data["chunks"]
            first = next(c for c in chunks if c["sound_start_s"] is not None)
            text = next(u for u in data["units"] if u.get("reply", {}).get("first_text_s"))
            onset = data["units"][first["seq"]-1]["sent_s"]
            cases.append(dict(identity=identity, markers=marker, pcm=check["output_sha256"],
                              text=check["text"], first_signal_unit=first["seq"],
                              initial_ms=dict(
                                  text=round(1000*(text["reply"]["first_text_s"] - text["sent_s"]), 2),
                                  pcm=round(1000*(first["arrival_s"] - onset), 2)),
                              lead_ms=check["audio_after_text_ms"]))
        mismatch = sorted(set(k for c in cases[1:] for k in ("markers", "pcm", "text", "identity")
                              if cases[0][k] != c[k]))
        if "identity" in mismatch:
            raise ValueError(f"{name} mismatched inputs")
        reports.append(dict(case=name[:-5], mismatch=mismatch, baseline_sha256=cases[0]["pcm"],
                            stages=[{k: c[k] for k in ("first_signal_unit", "initial_ms", "lead_ms")}
                                    for c in cases]))
    return reports


def snapshots(log, mode, sessions):
    # The server may continue with separate cancellation or client tests.
    # Only use the leading, complete sessions of this ordered speaking suite.
    blocks = log.read_text().split("omni_duplex_session_end: session destroyed")
    runs = [block for block in blocks[:-1] if "reply snapshot device=" in block][:sessions]
    if len(runs) != sessions:
        raise ValueError(f"{log} expected {sessions} complete speaking sessions")
    counts = [block.count("reply snapshot device=") for block in runs]
    profile = re.findall(r"reply snapshot device=(\d+) bytes=(\d+) host=(\d+) ms=([\d.]+)", "\n".join(runs))
    if not profile or any(int(d) != mode for d, *_ in profile):
        raise ValueError(f"{log} missing marker or fallback")
    times = [float(ms) for _, _, _, ms in profile]
    return dict(count=len(times), per_session=counts, median_ms=round(median(times), 3),
                elapsed_ms=times, max_host_bytes=max(int(b) for _, _, b, _ in profile))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prior", type=Path)
    parser.add_argument("early", type=Path)
    parser.add_argument("--device", type=Path)
    parser.add_argument("--host-log", type=Path)
    parser.add_argument("--device-log", type=Path)
    args = parser.parse_args()
    pairs = compare(args.prior, args.early, args.device)
    result = dict(order=["wait", "stream"] + (["device"] if args.device else []), pairs=pairs)
    if args.host_log:
        result["host"] = snapshots(args.host_log, 0, len(pairs))
    if args.device_log:
        result["device"] = snapshots(args.device_log, 1, len(pairs))
    if args.host_log and args.device_log and result["host"]["per_session"] != result["device"]["per_session"]:
        raise ValueError("unmatched checkpoint counts")
    print(json.dumps(result, indent=2))
    if any(row["mismatch"] for row in pairs):
        raise SystemExit("output changed, review before enabling")
