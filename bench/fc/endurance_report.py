#!/usr/bin/env python3
"""Verify synthetic endurance.py traces and print one compact JSON record each.

Use only the synthetic fixtures. Public assistant text is preserved literally.
Step times are median, p95 and max in ms. Forecast checks are keyword matches.
"""
import argparse
import json
from pathlib import Path
import re

from endurance import LEAD, LOW, replay, score
from receipts import ms


def review(data):
    seconds, crossing = data["seconds"], data.get("crossing", False)
    result = {k: data[k] for k in ("seconds", "mode", "paced", "walk", "expect_full")}
    result.update(crossing=crossing, model=data["long"]["model"], issues=[])
    issues = result["issues"]
    if data["failures"]:
        issues.append("replay reported failures")
    if crossing and (seconds != LEAD or data["walk"] or data["expect_full"]):
        issues.append("incompatible crossing fixture")
    # The first traces stored the requested low mark inside the summary.
    old = data["long"].get("summary", {}).get("crossing", {}).get("low")
    low = data.get("crossing_low", old if old is not None else LOW)
    if crossing and (low not in (720, LOW) or old not in (None, low)):
        issues.append("invalid crossing target")
    stale = "unknown"
    for name in ("long", "reset"):
        session = data[name]
        rows, calls = session["units"], session["calls"]
        reset = name == "reset"
        trim, full = crossing and not reset, data["expect_full"] and not reset
        expected = 24 if reset else LEAD + 24 if trim else seconds + 48
        status = "complete"
        if "failure" in session:
            status = "context_full" if re.search(r"\bcontext_full\b", session["failure"]) else "unexpected_failure"
        if full:
            if status != "context_full" or not 24 <= len(rows) < seconds + 24:
                issues.append("expected context_full during observation")
        elif status != "complete" or len(rows) != expected:
            issues.append(f"{name} incomplete")
        if not rows:
            issues.append(f"{name} missing receipts")
            continue
        rejected = session.get("stale_rejected") == stale
        if session["model"] != result["model"] or not rejected:
            issues.append(f"{name} model or stale ID check failed")
        ids = [c["id"] for c in calls]
        expected_calls = 1 if reset or trim or full else 2
        if len(ids) != expected_calls or len(ids) != len(set(ids)) or not all(ids):
            issues.append(f"{name} unexpected calls")
        if ids:
            stale = ids[-1]
        # Recompute the request, arguments, +8 result, duplicate rejection,
        # private marker and (when requested) actual first trim checks.
        try:
            score(session, seconds, reset, crossing, low if low in (720, LOW) else LOW)
        except ValueError as exc:
            issues.append(f"{name} transaction or answer check failed")
            # Only publish text after the replay's private marker check.
            if "answers" not in session["summary"] or str(exc) == "private marker in answer":
                continue
        summary = result[name] = session["summary"]
        summary.update(status=status, elapsed_s=round(summary["elapsed_s"], 3),
                       quiet=sum(u["listen"] for u in rows), stale_rejected=rejected,
                       step_ms=ms(u["processed"]["total_ms"] for u in rows))
        if status == "context_full":
            summary["failed_seq"] = len(rows) + 1
        for answer, call in zip(summary["answers"], calls, strict=True):
            pos = call["result_seq"]
            answer.update(seq=call["seq"], result_seq=pos, duplicate_rejected=call["duplicate_rejected"])
            if not answer["forecast"] or pos > len(rows):
                issues.append(f"{name} missing forecast")
            # Earlier endurance captures recorded the checked result sequence only.
            if "accepted_s" in call and pos <= len(rows):
                if not rows[pos - 2]["processed_s"] <= call["accepted_s"] <= rows[pos - 1]["processed_s"]:
                    issues.append(f"{name} result time outside unit")
                answer["accepted_s"] = round(call["accepted_s"], 3)
        quiet = set() if reset else set(range(25, 25 + seconds))
        if trim:
            pos = calls[0]["result_seq"]
            quiet = {*range(1, LEAD + 1), pos - 1, pos}
        summary["text"] = []
        samples = 0
        for i, u in enumerate(rows, 1):
            replay.check(u, seq=i, start_sample=(i-1)*replay.RATE, end_sample=i*replay.RATE, listen=i in quiet)
            replay.processed(u["processed"], u, "endurance", True)
            picture = data["walk"] and i in quiet and i - 24 in range(15, 901, 15) and i - 24 != 210
            if ("image_sha256" in u) != picture or (picture and u.get("image_seq") != i):
                raise ValueError("unexpected walk picture")
            if reply := u.get("reply"):
                if u["listen"] or reply["status"] != "completed":
                    raise ValueError("unexpected quiet or incomplete response")
                samples += reply["samples"]
                if reply["text"]:
                    summary["text"].append([i, reply["text"]])
        summary["samples"] = samples
        if bool(samples) != (data["mode"] == "audio"):
            issues.append(f"{name} output mode mismatch")
    if all(k in result for k in ("long", "reset")) and result["long"]["first"] != result["reset"]["first"]:
        issues.append("context failed to reset")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("traces", type=Path, nargs="+")
    failed = False
    for path in parser.parse_args().traces:
        try:
            row = review(json.loads(path.read_text()))
        except (ValueError, KeyError, TypeError, IndexError):
            row = {"issues": ["invalid or inconsistent endurance trace"]}
        print(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
        failed |= bool(row["issues"])
    if failed:
        raise SystemExit("inspect failed endurance evidence")
