
import argparse
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile

from stockbench import backend
from stockbench.engines.souffle import adapt, environment
from stockbench.engines.intervals import read_closure, read_facts, write_closure
from .compile import compile_program
from .io import event, save, sha
from .process import monitor


def command(method, source, dest, args, binary=None):
    result = [
        sys.executable,
        "-B",
        "-m",
        "stockbench.experiments.materialise",
        method,
        str(source),
        str(dest),
    ]
    if method == "nemo":
        result += ["--executable", str(args.nemo)]
    elif method in ("souffle", "compiled"):
        result += ["--executable", str(args.souffle)]
        if args.runtime:
            result += ["--runtime", str(args.runtime)]
        if binary:
            result += ["--binary", str(binary)]
    return result


def compare(folder, result, reference):
    if result["status"] != "ok":
        return result
    actual = read_closure(folder / "output/closure.csv")
    missing, extra = reference - actual, actual - reference
    result.update(
        status="equal" if not missing and not extra else "difference",
        missing=len(missing),
        extra=len(extra),
        actual=len(actual),
    )
    if missing or extra:
        write_closure(folder / "missing.csv", sorted(missing))
        write_closure(folder / "extra.csv", sorted(extra))
    return result


def run(args):
    source, out = args.input.resolve(), args.output.resolve()
    out.mkdir(parents=True)
    reference = (
        read_closure(args.reference)
        if args.reference.suffix == ".csv"
        else set(read_facts(args.reference))
    )
    frozen = {name: sha(source / name) for name in ("facts.txt", "program.rules")}
    spec = {
        "methods": args.methods,
        "warmups": 1,
        "repeats": args.repeats,
        "timeout_s": args.timeout,
        "pss_sampling_ms": 20,
        "memory_limit_gib": 5,
        "python": platform.python_version(),
        "meteor_commit": backend.COMMIT,
        "input_sha256": frozen,
        "reference_sha256": sha(args.reference),
        "boundary": "fresh worker: facts/program to complete canonical output; comparison outside timer",
    }
    spec["executables"] = {}
    for name in ("nemo", "souffle"):
        executable = getattr(args, name)
        if executable is not None:
            version = subprocess.check_output(
                [str(executable), "--version"],
                text=True,
                env=environment(args.runtime if name == "souffle" else None),
            ).strip()
            spec["executables"][name] = {"sha256": sha(executable), "version": version}
    save(out / "protocol.json", spec)
    event(out, "campaign_start", **spec)
    binary = None
    if "compiled" in args.methods:
        if args.compile_cache is None:
            binary = compile_program(
                source, out / "build", executable=args.souffle, runtime=args.runtime, campaign=out
            )
        else:
            args.compile_cache.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="stockbench-schema-") as temp:
                stage = Path(temp)
                adapt(source, stage)
                program_sha = sha(stage / "program.dl")
            folder = args.compile_cache / program_sha
            binary = folder / "program"
            if binary.exists():
                receipt = json.loads((folder / "result.json").read_text(encoding="utf-8"))
                if (
                    receipt["program_sha256"] != program_sha
                    or sha(binary) != receipt["binary_sha256"]
                ):
                    raise ValueError(
                        "Cached compilation differs from its recorded program or binary"
                    )
                event(out, "compile_reuse", program_sha256=program_sha, binary_sha256=sha(binary))
            else:
                binary = compile_program(
                    source, folder, executable=args.souffle, runtime=args.runtime, campaign=out
                )
    eligible = []
    for method in args.methods:
        folder = out / "checks" / method
        result = monitor(
            command(method, source, folder / "output", args, binary),
            folder,
            campaign=out,
            timeout=args.timeout,
        )
        result = compare(folder, result, reference)
        save(folder / "result.json", result)
        event(out, "check_end", method=method, **result)
        if result["status"] == "equal":
            eligible.append(method)
    readings = []
    
    for repeat in range(args.repeats + 1):
        offset = repeat % len(eligible) if eligible else 0
        for position, method in enumerate(eligible[offset:] + eligible[:offset]):
            folder = out / "timing" / f"r{repeat}_{method}"
            result = monitor(
                command(method, source, folder / "output", args, binary),
                folder,
                campaign=out,
                timeout=args.timeout,
            )
            result = compare(folder, result, reference)
            result.update(
                method=method,
                repeat=repeat,
                position=position,
                phase="warmup" if repeat == 0 else "measured",
            )
            save(folder / "result.json", result)
            event(out, "measurement_end", **result)
            readings.append(result)
            if result["status"] != "equal":
                raise RuntimeError(f"Measured run differs or failed: {folder}")
    if (
        frozen != {name: sha(source / name) for name in frozen}
        or sha(args.reference) != spec["reference_sha256"]
    ):
        raise ValueError("Inputs or reference changed during experiment")
    summary = {}
    for method in eligible:
        rows = [r for r in readings if r["method"] == method and r["phase"] == "measured"]
        summary[method] = {
            key: statistics.median(r[key] for r in rows) for key in ("seconds", "peak_pss_mib")
        }
    save(out / "summary.json", summary)
    event(out, "campaign_end", eligible=eligible, summary=summary)
    if len(eligible) != len(args.methods):
        raise RuntimeError("Some methods failed full-answer validation; see checks/")
    print(json.dumps(summary, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--methods",
        nargs="+",
        choices=("meteor", "nemo", "souffle", "compiled"),
        default=["meteor"],
    )
    parser.add_argument("--nemo", type=Path)
    parser.add_argument("--souffle", type=Path)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--compile-cache", type=Path)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()
    if args.repeats < 1 or args.timeout <= 0:
        parser.error("repeats and timeout must be positive")
    if len(set(args.methods)) != len(args.methods):
        parser.error("methods must be distinct")
    if "nemo" in args.methods and args.nemo is None:
        parser.error("--nemo is required")
    if {"souffle", "compiled"} & set(args.methods) and args.souffle is None:
        parser.error("--souffle is required")
    if "compiled" in args.methods and args.runtime is None:
        parser.error("compiled execution needs the Soufflé development runtime prefix")
    for name in ("input", "reference", "output", "nemo", "souffle", "runtime", "compile_cache"):
        value = getattr(args, name)
        if value is not None:
            setattr(args, name, value.resolve())
    run(args)


if __name__ == "__main__":
    main()
