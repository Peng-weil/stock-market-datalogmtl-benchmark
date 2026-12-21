
import argparse
import json
from pathlib import Path
import subprocess
import sys

from stockbench.experiments.io import event, save, sha


def launch(output, label, command):
    event(output, "launch", label=label, command=command)
    with (output / (label + ".log")).open("w", encoding="utf-8") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
    event(output, "finish", label=label, exit=result.returncode)
    if result.returncode:
        raise RuntimeError(f"Run failed; see {output / (label + '.log')}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("materialisation", "queries", "windows"))
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", action="append")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument(
        "--methods",
        nargs="+",
        choices=("meteor", "nemo", "souffle", "compiled"),
        default=["meteor"],
    )
    parser.add_argument(
        "--strategies", nargs="+", choices=("full", "magic", "postgresql"), default=["full"]
    )
    parser.add_argument("--nemo", type=Path)
    parser.add_argument("--souffle", type=Path)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--dmt", type=Path)
    parser.add_argument("--postgres-bin", type=Path)
    parser.add_argument("--dred-source", type=Path)
    args = parser.parse_args()
    if args.case and args.task != "materialisation":
        parser.error("--case applies only to materialisation")
    root, output = args.inputs.resolve(), args.output.resolve()
    spec = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    for name, expected in spec["files"].items():
        if sha(root / name) != expected:
            raise ValueError(f"Frozen paper input changed: {name}")
    if args.task == "materialisation" and not spec.get("materialisation"):
        parser.error("This input batch has no materialisation cases")
    if args.task == "queries" and not spec.get("queries"):
        parser.error("This input batch has no formal-query references")
    if args.task == "windows" and not spec.get("windows"):
        parser.error("This input batch has no window chains")
    output.mkdir(parents=True)
    event(output, "start", task=args.task, command=sys.argv)
    prefix = [sys.executable, "-B", "-m"]
    if args.task == "materialisation":
        names = args.case or (
            ["layered_1y_7_deep"] if args.smoke else list(spec["materialisation"])
        )
        if not set(names) <= spec["materialisation"].keys():
            parser.error("Unknown materialisation case")
        for name in names:
            source = root / "materialisation" / name
            command = [
                *prefix,
                "stockbench.experiments.benchmark",
                "--input",
                str(source),
                "--reference",
                str(source / "reference.csv"),
                "--output",
                str(output / name),
                "--methods",
                *args.methods,
                "--repeats",
                "1" if args.smoke else "5",
                "--compile-cache",
                str(output / "compilation"),
            ]
            for flag in ("nemo", "souffle", "runtime"):
                value = getattr(args, flag)
                if value is not None:
                    command += ["--" + flag, str(value.resolve())]
            launch(output, name, command)
    elif args.task == "queries":
        command = [
            *prefix,
            "stockbench.experiments.queries",
            "--input",
            str(root / "materialisation" / spec["queries"]["input_case"]),
            "--questions",
            str(root / "queries/questions.csv"),
            "--reference",
            str(root / "queries/reference.csv"),
            "--output",
            str(output / "formal192"),
            "--strategies",
            *args.strategies,
            "--repeats",
            "1" if args.smoke else "3",
        ]
        for flag in ("dmt", "postgres-bin"):
            value = getattr(args, flag.replace("-", "_"))
            if value is not None:
                command += ["--" + flag, str(value.resolve())]
        launch(output, "formal192", command)
    else:
        if args.dred_source is None:
            parser.error("--dred-source is required for window maintenance")
        chains = spec["windows"]
        if args.smoke:
            chains = [c for c in chains if c["stock"] in ("002371", "market")]
        for trial in range(1, 2 if args.smoke else 4):
            groups = ("basic", "multihop", "deep", "cross", "drawdown", "reachability")
            offset = (trial - 1) % len(groups)
            for group in groups[offset:] + groups[:offset]:
                for chain in [c for c in chains if c["group"] == group]:
                    label = f"r{trial}_{group}_{chain['stock']}"
                    command = [
                        *prefix,
                        "stockbench.experiments.windows",
                        "--chain",
                        str(root / chain["file"]),
                        "--program",
                        str(root / "programs" / (group + ".rules")),
                        "--expected-sha256",
                        chain["sha256"],
                        "--dred-source",
                        str(args.dred_source.resolve()),
                        "--group",
                        group,
                        "--stock",
                        chain["stock"],
                        "--trial",
                        str(trial),
                        "--output",
                        str(output / label),
                    ]
                    if args.smoke:
                        command += ["--limit", "3"]
                    launch(output, label, command)
    save(output / "complete.json", {"status": "passed", "task": args.task, "smoke": args.smoke})
    event(output, "complete", task=args.task)


if __name__ == "__main__":
    main()
