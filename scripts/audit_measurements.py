
import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import median, quantiles


def rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def equal(actual, expected, label):
    if not math.isclose(float(actual), float(expected), rel_tol=1e-11, abs_tol=1e-10):
        raise ValueError(f"{label}: {actual} differs from {expected}")


def audit(data):
    readings = defaultdict(list)
    raw_materialisation = rows(data / "materialisation-readings.csv")
    for row in raw_materialisation:
        if row["status"] != "equal":
            raise ValueError("Materialisation run did not have matching answers")
        if row["phase"] == "measured":
            readings[row["case"], row["method"]].append(row)
    summary = rows(data / "materialisation.csv")
    if len(summary) != 144 or len(readings) != 144:
        raise ValueError("Expected 36 configurations and four execution methods")
    for row in summary:
        recorded = readings[row["case"], row["method"]]
        if len(recorded) != 5 or {int(r["repeat"]) for r in recorded} != {1, 2, 3, 4, 5}:
            raise ValueError("Expected five measured runs")
        for field in ("seconds", "peak_pss_mib"):
            values = [float(r[field]) for r in recorded]
            q1, _, q3 = quantiles(values, n=4, method="inclusive")
            for suffix, value in (("median", median(values)), ("q1", q1), ("q3", q3)):
                equal(
                    value,
                    row[field + "_" + suffix],
                    f"{row['case']}/{row['method']}/{field}/{suffix}",
                )
    responses = rows(data / "query-responses.csv")
    if len(responses) != 3456 or any(r["answer"] != r["reference"] for r in responses):
        raise ValueError("Query response inventory or answers differ")
    grouped = defaultdict(list)
    for r in responses:
        grouped[r["strategy"], r["pass"], int(r["position"])].append(r)
    if len(grouped) != 1152 or any(len(v) != 3 for v in grouped.values()):
        raise ValueError("Expected three sessions per query and pass")
    for r in rows(data / "query-summary.csv"):
        name = r["strategy"]
        equal(
            median(int(v["elapsed_ns"]) / 1e9 for v in grouped[name, "first", 1]),
            r["first_1_s"],
            name + "/first",
        )
        equal(
            median(int(v["elapsed_ns"]) / 1e9 for v in grouped[name, "first", 192]),
            r["first_192_s"],
            name + "/batch",
        )
        equal(
            median(int(v["pass_elapsed_ns"]) / 1e6 for v in grouped[name, "replay", 192]),
            r["replay_192_ms"],
            name + "/replay",
        )
    for r in rows(data / "query-cumulative.csv"):
        values = [
            int(v["elapsed_ns"]) / 1e9 for v in grouped[r["strategy"], "first", int(r["position"])]
        ]
        for field, value in (
            ("median", median(values)),
            ("min", min(values)),
            ("max", max(values)),
        ):
            equal(value, r["first_" + field + "_s"], "cumulative/" + field)

    windows = defaultdict(list)
    raw_windows = rows(data / "window-readings.csv")
    for r in raw_windows:
        if (
            int(r["missing"])
            or int(r["extra"])
            or not r["full_sha256"] == r["maintained_sha256"] == r["reference_sha256"]
        ):
            raise ValueError("Window output fingerprints differ")
        windows[r["group"], r["stock"], r["window"]].append(r)
    paired = rows(data / "window-paired.csv")
    if len(raw_windows) != 65736 or (len(windows), len(paired)) != (21912, 21912):
        raise ValueError("Unexpected window measurement inventory")
    by_group = defaultdict(list)
    index = {}
    for r in paired:
        key = r["group"], r["stock"], r["window"]
        measured = windows[key]
        if len(measured) != 3 or {int(r["trial"]) for r in measured} != {1, 2, 3}:
            raise ValueError("Expected three runs per update")
        inc, fresh = [
            median(float(v[field]) for v in measured) * 1000
            for field in ("maintenance_s", "recompute_s")
        ]
        equal(inc, r["maintenance_ms"], str(key))
        equal(fresh, r["recompute_ms"], str(key))
        equal(inc / fresh, r["ratio"], str(key) + "/ratio")
        by_group[r["group"]].append(r)
        index[key] = r
    for r in rows(data / "window-summary.csv"):
        values = by_group[r["group"]]
        if len(values) != int(r["updates"]):
            raise ValueError("Window summary update count differs")
        for field in ("maintenance_ms", "recompute_ms"):
            equal(median(float(v[field]) for v in values), r[field], r["group"] + "/" + field)
    points = rows(data / "window-output-points.csv")
    if len(points) != 21912:
        raise ValueError("Missing output-change observations")
    for r in points:
        raw = index[r["group"], r["stock"], r["window"]]
        if int(r["changes"]) != int(raw["removed_outputs"]) + int(raw["added_outputs"]):
            raise ValueError("Output-change count differs from paired window record")
    return {
        "passed": True,
        "materialisation_configurations": 36,
        "execution_configurations": 144,
        "materialisation_readings": len(raw_materialisation),
        "query_responses": len(responses),
        "window_readings": len(raw_windows),
        "distinct_updates": len(paired),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("measurements/data"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.data)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
