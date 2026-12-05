
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from stockbench.engines.intervals import read_closure, read_facts
from stockbench.experiments.io import sha

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=ROOT / "verification/cases")
    parser.add_argument("--instance", type=Path, help="optional generated 32-stock instance")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--methods", nargs="+", choices=("meteor", "nemo", "souffle"), default=["meteor"]
    )
    parser.add_argument("--nemo", type=Path)
    parser.add_argument("--souffle", type=Path)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    for method in ("nemo", "souffle"):
        if method in args.methods and getattr(args, method) is None:
            parser.error(f"--{method} is required")
    if len(set(args.methods)) != len(args.methods):
        parser.error("methods must be distinct")
    inventory = json.loads((args.cases / "manifest.json").read_text(encoding="utf-8"))
    for area, expected in {"clauses": 52, "operators": 24, "recursive": 4}.items():
        actual = [p for p in (args.cases / area).iterdir() if p.is_dir()]
        if len(actual) != expected:
            raise ValueError(f"Incomplete case inventory: {area}: {len(actual)} != {expected}")
    for name, expected in inventory["files"].items():
        if sha(args.cases / name) != expected:
            raise ValueError(f"Frozen diagnostic case differs: {name}")
    out = args.output.resolve()
    out.mkdir(parents=True)
    cases = []
    for area in ("operators", "recursive", "clauses"):
        for folder in sorted((args.cases / area).iterdir()):
            cases.append(
                (area + "_" + folder.name, folder.resolve(), folder.resolve() / "expected.txt")
            )
    if args.instance:
        for group in ("layered", "cross", "drawdown", "tree"):
            folder = args.instance.resolve() / "windows/0001" / group
            cases.append(("instance_" + group, folder, folder / "closure.csv"))

    def event(kind, **fields):
        with (out / "events.jsonl").open("a", encoding="utf-8") as stream:
            print(
                json.dumps(
                    {"utc": datetime.now(timezone.utc).isoformat(), "event": kind, **fields}
                ),
                file=stream,
                flush=True,
            )
            os.fsync(stream.fileno())

    results = []
    event("start", cases=len(cases), methods=args.methods)
    for name, source, expected_path in cases:
        reference = (
            read_closure(expected_path)
            if expected_path.suffix == ".csv"
            else set(read_facts(expected_path))
        )
        for method in args.methods:
            dest = out / name / method
            dest.parent.mkdir(exist_ok=True)
            command = [
                sys.executable,
                "-B",
                "-m",
                "stockbench.experiments.materialise",
                method,
                str(source),
                str(dest),
            ]
            if method != "meteor":
                command += ["--executable", str(getattr(args, method).resolve())]
            if method == "souffle" and args.runtime:
                command += ["--runtime", str(args.runtime.resolve())]
            event("case_start", case=name, method=method, command=command)
            started = time.monotonic()
            with dest.with_suffix(".log").open("w") as log:
                run = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
            record = {
                "case": name,
                "method": method,
                "exit": run.returncode,
                "seconds": time.monotonic() - started,
                "passed": False,
            }
            if run.returncode == 0:
                actual = read_closure(dest / "closure.csv")
                record.update(
                    expected=len(reference),
                    actual=len(actual),
                    missing=len(reference - actual),
                    extra=len(actual - reference),
                    passed=actual == reference,
                )
            results.append(record)
            event("case_end", **record)
            if not record["passed"]:
                (out / "failure.json").write_text(json.dumps(record, indent=2) + "\n")
                raise RuntimeError(f"Complete answers differ or execution failed: {name}/{method}")
    (out / "summary.json").write_text(
        json.dumps(
            {"passed": True, "cases": len(cases), "runs": len(results), "results": results},
            indent=2,
        )
        + "\n"
    )
    event("complete", cases=len(cases), runs=len(results))
    print(f"{len(results)} complete-answer comparisons passed")


if __name__ == "__main__":
    main()
