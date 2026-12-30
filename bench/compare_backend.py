#!/usr/bin/env python3
"""Check matched inputs, speech and hardware queue selections before summarizing."""
from argparse import ArgumentParser
import json
from pathlib import Path
from statistics import median


def summarize(rows):
    groups = {}
    for row in rows:
        name = row["provider"].split()[0]
        if not row.get("graphs"):
            raise ValueError(f"{name} missing counters")
        cap = "operator:2" if name.endswith(("queue", "both")) else "1"
        if row["cap"] != cap:
            raise ValueError(f"{name} expected queue cap {cap}")
        for key in ("input_sha256", "session_update_sha256", "model", "samples", "text",
                    "output_sha256", "speech_id_trace"):
            if row[key] != rows[0][key]:
                raise ValueError(f"{name} mismatch in {key}")
        groups.setdefault(name, []).append(row)
    if not groups:
        raise ValueError("empty comparison")
    for name, records in groups.items():
        if sorted(r["trial"] for r in records) != [1, 2, 3]:
            raise ValueError(f"{name} expected exactly three trials")
        out = {"name": name}
        for key in ("elapsed_s", "input_rtf", "output_ratio", "first_pcm_ms", "fifth_wave_ms",
                    "decode_tps", "prefill_tps"):
            out[key] = median(r[key] for r in records)
        for key in ("apm_ms", "wave_ms", "talk_ms", "step_ms"):
            out[key] = median(r[key][0] for r in records)
        for key in ("captures", "launches", "reuses"):
            out[key] = median(r["graphs"][key] for r in records)
        yield out


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("reports", nargs="+", type=Path, help="one JSONL file per decoder")
    for path in p.parse_args().reports:
        for summary in summarize([json.loads(s) for s in path.read_text().splitlines()]):
            print(json.dumps(summary, allow_nan=False))
