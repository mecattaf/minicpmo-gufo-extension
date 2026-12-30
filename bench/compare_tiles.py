#!/usr/bin/env python3
"""Compare verified video_report --order tile files to a same-build selector control."""
import argparse
import json
from pathlib import Path


def load(path):
    row = json.loads(path.read_text())
    if (row.get("case") != "video-1080-1" or not row.get("fixture_verified")
            or row.get("units") != 16 or row.get("image_count") != 16
            or row.get("visual_per_frame") != [444] or row.get("slice_cap") != 6):
        raise ValueError(f"{path} expected a verified 444-token 1080p replay")
    return row


def compare(control, trial):
    for key in ("model", "input_sha256", "session_update_sha256", "prefill_tokens"):
        if control[key] != trial[key]:
            raise ValueError(f"{key} changed")
    result = dict(provider=trial["provider"], build=trial["build"],
                  prefill_gain_pct=round(100*(trial["prefill_tps"]/control["prefill_tps"]-1), 2),
                  step_reduction_pct=round(100*(1-trial["mean_step_ms"]/control["mean_step_ms"]), 2),
                  end_lag_ms=trial["last_lag_ms"], late_units=trial["late_units"])
    for key in ("samples", "text", "output_sha256", "context", "decode_tokens"):
        if control[key] != trial[key]:
            raise ValueError(f"{key} differs, inspect before reporting paired rates")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("trials", type=Path, nargs="+")
    args = parser.parse_args()
    base = load(args.control)
    for f in args.trials:
        print(json.dumps(compare(base, load(f)), allow_nan=False))
