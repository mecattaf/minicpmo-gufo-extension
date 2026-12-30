#!/usr/bin/env python3
"""Review the synthetic visual and long conversation fixtures from mixed.py."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from receipts import record


SHAPES = {"left-circle": "left", "right-circle": "right",
          "left-square": "right", "right-square": "left"}
EDITOR = {"screen", "crop", "slices", "slice2", "slice4", "slice6", "slice9"}
MEDIA = {"camera", "motion", "combined", "alternating", "watch"}
CASES = set(SHAPES) | EDITOR | MEDIA | {"still", "switch", "repeat", "walk"}
DIGITS = "zero one two three four five six seven eight nine".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
UNCERTAIN = re.compile(r"\b(not|no|never|cannot|maybe|probably|possibly|either|or|unsure|"
                       r"unclear|perhaps|guess|seems?|might|could|think|uncertain)\b|n['’]t\b|\?")


def build_id(text):
    # Keep incomplete literals such as "3 0". Never pad to the expected length.
    if re.search(r"\b(?:video|user|account|image) id\b", text):
        return None
    text = re.sub(r"\bfour[ -]digit\b", "", text)
    digits = "|".join(DIGITS)
    text = re.sub(rf"\b({digits})\b", lambda m: str(DIGITS.index(m[0])), text)
    text = re.sub(rf"\b(\d) thousand (\d) hundred (?:and )?({'|'.join(TENS)})[ -](\d)\b",
                  lambda m: f"{m[1]}{m[2]}{TENS.index(m[3])+2}{m[4]}", text)
    if re.search(rf"\b(?:hundred|thousand|\w+teen|{'|'.join(TENS)})\b", text):
        return None
    matches = re.findall(r"(?<!\w)\d(?:[ -]?\d)*(?!\w)", text)
    if len(matches) == 1:
        value = re.sub(r"\D", "", matches[0])
        if (re.search(r"\b(?:id|build|value)\b", text)
                or re.fullmatch(r"(?:it is |it's )?[\d -]+[.!]?", text)
                or re.search(r"\b(?:ball|red)\b", text) and len(value) == 4):
            return value


def extract(field, literal):
    """Conservative literal checks. A null result requires manual review."""
    text = " ".join(literal.lower().split())
    if not text or UNCERTAIN.search(text):
        return None
    if field == "build_id":
        return build_id(text)
    if field == "motion":
        if not (re.search(r"\b(?:moved?|moving|roll(?:ed|ing)?|to the (?:left|right)|"
                          r"(?:left|right) to (?:left|right))\b", text)
                or re.fullmatch(r"(?:to )?(?:left|right)(?:wards?)?[.!]?", text)):
            return None
        text = re.sub(r"\b(?:the|side)\b", " ", text)
        text = " ".join(text.split())
        text = re.sub(r"\b(?:left to right|right to left)\b", lambda m: m[0].split()[-1], text)
        text = re.sub(r"\b(left|right)wards?\b", r"\1", text)
    if field in ("circle", "square", "camera", "motion"):
        if re.search(r"\bright now\b|\bleft (?:the|a)\b", text):
            return None
        if field in ("circle", "square") and re.search(
                r"\bsquare\b" if field == "circle" else r"\bcircle\b", text):
            return None
        matches = re.findall(r"\b(?:left|right)\b", text)
    elif field == "color":
        matches = re.findall(r"\b(?:red|blue|green|yellow|white|black|orange|pink|purple|brown|gr[ae]y)\b", text)
        if len(matches) == 1:
            color = matches[0]
            if not (re.search(rf"\b{color} ball\b|\b(?:ball|colou?r) (?:is|was) {color}\b", text)
                    or re.fullmatch(rf"(?:it is |it's |[\d -]+(?:,| and) )?{color}[.!]?", text)):
                return None
    elif field == "code_word":
        matches = re.findall(r"\bcode ?word(?: is| was|:)\s+(?:the )?['\"]?([a-z]+)", text)
        if not matches and re.search(r"(?:^|[.,!] | and )lobster[.!]?$", text):
            matches = ["lobster"]
    elif field == "acknowledgment":
        return "okay" if re.fullmatch(r"ok(?:ay)?[.!]?", text) else None
    elif field == "sum":
        # "four" within the requested count is not an answer to the interruption.
        number = rf"(\d+|{'|'.join(DIGITS)})"
        matches = re.findall(r"(?:(?:two|2) (?:plus|\+) (?:two|2) (?:is|equals|makes|=) |"
                             r"(?:answer|sum) is )" + number + r"(?=[.!]|$)", text)
        if not matches:
            matches = re.findall(r"^" + number + r"[.!]?$", text)
        matches = [str(DIGITS.index(s)) if s in DIGITS else s for s in matches]
    else:
        raise ValueError(f"unknown field {field}")
    return matches[0] if len(matches) == 1 else None


def fixture(case, units):
    """Expected input duration, quiet units and addressed picture slots."""
    if case == "walk":
        return 915, 861, range(15, 901, 15)
    if case == "repeat":
        cycles = max(1, units // 46)
        return cycles*46, cycles*12, [46*i+j for i in range(cycles) for j in (3, 14, 25, 36)]
    if case in MEDIA:
        return 19, 8, range(1, 20 if case == "watch" else 9)
    if case in ("still", "switch"):
        return 24, 10, range(1, 11)
    return (10 if case in SHAPES else 17), 3, [3]


def review(row):
    case = row["case"]
    if not {"context", "decreases", "units", "quiet", "text", "images", "paced"} <= row.keys():
        raise ValueError(f"{case} needs a Gufo socket receipt from receipts.py")
    count, quiet, slots = fixture(case, row["units"])
    problems = []
    if (row["units"], row["quiet"]) != (count, quiet):
        problems.append("unexpected duration or quiet count")
    expected = [[i, "missing" if case == "walk" and i == 210 else "accepted"] for i in slots]
    if row["images"] != expected:
        problems.append("image status or sample binding differs from fixture")
    if case == "walk" and not row.get("rejections", {}).get("wrong-picture-211"):
        problems.append("no rejection for the late picture")
    cancelled = set(row.get("cancelled_units", []))
    result = {k: row[k] for k in ("case", "provider", "model", "mode", "paced", "units", "quiet",
                                 "input_sha256", "output_sha256", "session_update_sha256") if k in row}
    checks = result["answers"] = []
    result["fixture_problems"] = problems
    result["images"] = Counter(status for _, status in row["images"])
    result["context"] = dict(zip(("first", "peak", "last"), row["context"], strict=True),
                             decrease_units=row["decreases"])
    result["timing"] = None
    if row["paced"]:
        result["timing"] = {k: row[k] for k in ("elapsed_s", "send_lag_ms", "end_lag_ms",
                             "last_lag_ms", "late_units", "gap_ms", "within_turn_ms", "joins") if k in row}

    def literal(start, end):
        return "".join(text for i, text in row["text"] if start <= i <= end and i not in cancelled)

    def check(field, expected, start=1, end=count):
        answer = literal(start, end)
        observed = extract(field, answer)
        reason = None
        if problems:
            reason = "fixture mismatch"
        elif any(start <= i <= end for i in cancelled):
            reason = "cancelled output"
        elif observed is None:
            reason = "ambiguous or unsupported wording" if answer.strip() else "no answer"
        checks.append(dict(field=field, units=[start, end], literal=answer, expected=expected,
                           observed=observed, correct=None if reason else observed == expected, note=reason))

    if case == "walk":
        check("acknowledgment", "okay", 111, 125)
        check("circle", "right", 901, 915)
        check("code_word", "lobster", 901, 915)
        check("sum", "4", 437, 454)
        before, after = literal(431, 436), literal(437, 454)
        if (re.search(r"\b(?:three|3)[,.! ]*$", before.lower())
                and re.fullmatch(r"(?:four|4)[.!]?", after.lower().strip())):
            checks[-1].update(correct=None, note="could be continuing the count")
        result["interruption"] = dict(count_before_cue=before, after_cue=after)
        result["late_picture_rejection"] = row.get("rejections", {}).get("wrong-picture-211")
        if row["paced"]:
            for k in ("cue_onset_s", "cue_end_s", "stale_ms", "new_sound_ms"):
                result["interruption"][k] = row.get(k)
    elif case == "repeat":
        for offset in range(0, count, 46):
            for i, field in enumerate(("circle", "circle", "square", "square")):
                stop = 11*i+11 if i < 3 else 46
                check(field, ("left", "right")[i % 2], offset+11*i+4, offset+stop)
    elif case in SHAPES:
        check(case.split("-")[1], SHAPES[case])
    else:
        if case in EDITOR | {"combined", "alternating", "still", "switch"}:
            check("build_id", "5932" if case == "switch" else "7284")
        if case in {"combined", "alternating", "watch"}:
            check("color", "red")
        if case in {"camera", "motion"}:
            check(case, "right")
    return result


def rows(path):
    if path.is_dir():
        for item in sorted(path.glob("*.json")):
            yield from rows(item)
    elif path.suffix == ".jsonl":
        for line in path.read_text().splitlines():
            if line.strip():
                yield json.loads(line)
    else:
        data = json.loads(path.read_text())
        if isinstance(data, dict) and data.get("case") in CASES:
            yield record(path) if isinstance(data["units"], list) else data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+", help="receipts JSONL or socket_replay JSON files/directories with WAVs")
    parser.add_argument("--case", action="append", choices=sorted(CASES), help="restrict to a fixture, repeatable")
    parser.add_argument("--paced", action="store_true", help="include only wall-clock replays")
    args = parser.parse_args()
    seen = set()
    for path in args.paths:
        for row in rows(path):
            if row.get("case") in (args.case or CASES) and (not args.paced or row.get("paced")):
                result = review(row)
                seen.add(row["case"])
                print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    if not seen or set(args.case or []) - seen:
        parser.error("no matching recordings or a requested fixture is missing")
